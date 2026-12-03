"""Antigravity (AGY) host inheritance resolver: user config, enabled user plugins,
JSONC mcp_config.json, skills, and skills.json/plugins.json manifests.

Explicit boundaries:
- Never inherits AGY builtin plugins (/builtin/plugins/).
- Never inherits AGY rules (managed children load only Pi global context + <scope cwd>/SUBAGENT-PI.md).
- Never reads AGY OAuth token stores or ADC credentials; oauth/authProviderType/variables
  are diagnosed and excluded fail-closed.
"""
from __future__ import annotations
import json
from pathlib import Path
import re

from .common import AgentError
from .mcp_config import Diagnostic, MAX_MCP_SERVERS, _is_self_server

AGY_MCP_BASELINE = 'Antigravity plugin v1 + mcp_config.json (stdio/Streamable HTTP; fail-closed on oauth/ADC/variables)'
AGY_MCP_FIELD_COMPAT = {
    'command': ('mapped', '', 'stdio'),
    'args': ('mapped', '', 'stdio'),
    'env': ('mapped', '', 'stdio'),
    'cwd': ('mapped', '', 'stdio'),
    'url': ('mapped', '', 'http'),
    'serverUrl': ('mapped', '', 'http'),
    'headers': ('mapped', '', 'http'),
    'disabled': ('mapped', '', 'stdio http'),
    'enabledTools': ('mapped', '', 'stdio http'),
    'disabledTools': ('mapped', '', 'stdio http'),
    'timeoutSeconds': ('mapped', '', 'stdio http'),
    'tools': ('accepted_no_effect', 'AGY host eager/background hints have no child-side effect', 'stdio http'),
    'type': ('accepted_no_effect', 'transport hint inferred from command/url', 'stdio http'),
    'oauth': ('explicitly_unsupported', 'AGY OAuth requires a credential store managed children must not read or copy', 'http'),
    'authProviderType': ('explicitly_unsupported', 'AGY authProviderType (e.g. google_credentials) is not inherited into managed children', 'stdio http'),
    'variables': ('explicitly_unsupported', 'AGY interactive plugin variables are not inherited into managed children', 'stdio http'),
}
AGY_STDIO_KEYS = {f for f, (_, _, t) in AGY_MCP_FIELD_COMPAT.items() if 'stdio' in t}
AGY_HTTP_KEYS = {f for f, (_, _, t) in AGY_MCP_FIELD_COMPAT.items() if 'http' in t}
MAX_MANIFEST_DEPTH = 8
MAX_PLUGIN_COUNT = 64
UNEXPANDED_VAR_RE = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}')
_JSONC_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')
_JSONC_TRAILING_COMMA_RE = re.compile(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])')


def strip_jsonc(text: str) -> str:
    """Strip // comments, /* */ comments and trailing commas outside JSON strings."""
    no_comments = _JSONC_COMMENT_RE.sub(lambda m: m.group(0) if m.group(0)[0] == '"' else '', text.lstrip('\ufeff'))
    return _JSONC_TRAILING_COMMA_RE.sub(lambda m: m.group(0) if m.group(0)[0] == '"' else '', no_comments)


def load_jsonc(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError:
        raise AgentError('inheritance_source_unreadable', f'Cannot read {path}')
    if not raw.strip():
        return {}
    try:
        data = json.loads(strip_jsonc(raw))
    except ValueError:
        raise AgentError('inheritance_source_unreadable', f'Cannot parse JSONC {path}')
    if not isinstance(data, dict):
        raise AgentError('inheritance_source_unreadable', f'Expected JSON object in {path}')
    return data


def resolve_agy_home(inh: dict, source_env: dict | None) -> tuple[Path | None, str]:
    """Explicit trusted setting -> scope-bound ANTIGRAVITY_CONFIG_DIR -> ~/.gemini/config."""
    explicit = inh.get('agy_home')
    if explicit:
        home = Path(explicit).expanduser()
        if not home.is_dir():
            raise AgentError('inheritance_source_unreadable',
                             f'inheritance.agy_home does not exist: {home}')
        return home.resolve(), 'explicit'
    bound = (source_env or {}).get('ANTIGRAVITY_CONFIG_DIR')
    if isinstance(bound, str) and bound.strip():
        home = Path(bound).expanduser()
        if not home.is_dir():
            raise AgentError('inheritance_source_unreadable',
                             f'ANTIGRAVITY_CONFIG_DIR from the scope source does not exist: {home}')
        return home.resolve(), 'scope_env'
    home = Path.home() / '.gemini' / 'config'
    return (home.resolve(), 'user_default') if home.is_dir() else (None, 'user_default')


def read_agy_config(agy_home: Path | None) -> dict:
    return load_jsonc(agy_home / 'config.json') if agy_home is not None else {}


def _workspace_roots(project_cwd: str | None) -> list[Path]:
    """Walk from project_cwd up to the git root (if inside a repo), else [project_cwd]."""
    if not project_cwd:
        return []
    start = Path(project_cwd).expanduser().resolve()
    if not start.is_dir():
        return []
    chain: list[Path] = []
    cur = start
    while True:
        chain.append(cur)
        if (cur / '.git').exists() or cur.parent == cur:
            break
        cur = cur.parent
    # Outside a git repo, stay scoped to project_cwd so we never scan ancestor directories up to $HOME.
    return chain if (chain[-1] / '.git').exists() else [start]


def _dot_agent_dirs(root: Path) -> list[Path]:
    return [root / name for name in ('.agents', '.agent', '_agents', '_agent') if (root / name).is_dir()]


def _resolve_manifest_path(raw: str, dot_parent: Path, fallback_root: Path | None) -> Path:
    if raw.startswith('~/') or raw == '~':
        return Path(raw).expanduser().resolve()
    p = Path(raw)
    if p.is_absolute():
        return p.resolve()
    primary = (dot_parent / p).resolve()
    if primary.exists() or fallback_root is None:
        return primary
    alt = (fallback_root / p).resolve()
    return alt if alt.exists() else primary


def _compile_patterns(raw_list, label: str, scope: str, diagnostics: list[Diagnostic]) -> list[re.Pattern]:
    if raw_list is None:
        return []
    if not isinstance(raw_list, list):
        diagnostics.append(Diagnostic(scope, label, 'filter patterns must be a list'))
        return []
    patterns: list[re.Pattern] = []
    for item in raw_list:
        if not isinstance(item, str) or not item:
            continue
        try:
            patterns.append(re.compile(item))
        except re.error:
            diagnostics.append(Diagnostic(scope, label, f'invalid filter pattern {item!r}; ignored'))
    return patterns


def _filter_items(items: list[Path], inc: list[re.Pattern], exc: list[re.Pattern]) -> list[Path]:
    def matched(name: str, pats: list[re.Pattern]) -> bool:
        return any(p.fullmatch(name) or p.search(name) for p in pats)
    return [item for item in items if (not inc or matched(item.name, inc)) and not (exc and matched(item.name, exc))]


def _expand_manifest_items(manifest_path: Path, dot_parent: Path, fallback_root: Path | None,
                           scope: str, diagnostics: list[Diagnostic],
                           stack: frozenset[Path] = frozenset(), depth: int = 0) -> list[Path]:
    """Expand an AGY skills.json or plugins.json manifest into item directories (1-level deep)."""
    real = manifest_path.resolve()
    if depth > MAX_MANIFEST_DEPTH or real in stack or not real.is_file():
        return []
    next_stack = stack | {real}
    try:
        data = load_jsonc(real)
    except AgentError as exc:
        diagnostics.append(Diagnostic(scope, str(manifest_path), exc.message))
        return []
    items: list[Path] = []
    for inherit in data.get('inherits', []) if isinstance(data.get('inherits'), list) else []:
        if not isinstance(inherit, dict) or not isinstance(inherit.get('path'), str):
            continue
        target = _resolve_manifest_path(inherit['path'], dot_parent, fallback_root)
        inc = _compile_patterns(inherit.get('include_only'), str(manifest_path), scope, diagnostics)
        exc = _compile_patterns(inherit.get('exclude'), str(manifest_path), scope, diagnostics)
        inherited = _expand_manifest_items(target, target.parent, fallback_root, scope, diagnostics, next_stack, depth + 1)
        items.extend(_filter_items(inherited, inc, exc))
    for entry in data.get('entries', []) if isinstance(data.get('entries'), list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get('path'), str):
            continue
        target = _resolve_manifest_path(entry['path'], dot_parent, fallback_root)
        if not target.is_dir():
            diagnostics.append(Diagnostic(scope, str(target), f'manifest entry directory not found ({manifest_path.name})'))
            continue
        inc = _compile_patterns(entry.get('include_only'), str(target), scope, diagnostics)
        exc = _compile_patterns(entry.get('exclude'), str(target), scope, diagnostics)
        try:
            children = sorted(p for p in target.iterdir() if p.is_dir() and not p.name.startswith('.'))
        except OSError as err:
            diagnostics.append(Diagnostic(scope, str(target), f'not readable: {type(err).__name__}'))
            continue
        items.extend(_filter_items(children, inc, exc))
    return items


def _is_builtin_plugin(path: Path) -> bool:
    parts = [p.lower() for p in path.resolve().parts]
    return any(a == 'builtin' and b == 'plugins' for a, b in zip(parts, parts[1:]))


def _read_plugin_manifest(plugin_dir: Path, diagnostics: list[Diagnostic]) -> dict | None:
    for rel in (Path('.antigravity-plugin') / 'plugin.json', Path('plugin.json')):
        candidate = plugin_dir / rel
        if candidate.is_file():
            try:
                return load_jsonc(candidate)
            except AgentError as exc:
                diagnostics.append(Diagnostic('plugins', plugin_dir.name, exc.message))
                return None
    return None


def discover_agy_plugins(agy_home: Path | None, user_cfg: dict,
                         project_cwd: str | None) -> tuple[list[dict], list[Diagnostic]]:
    """Discover enabled user/workspace AGY plugins. Never loads builtin plugins or self.
    Global user plugins take precedence over untrusted workspace checkouts."""
    diagnostics: list[Diagnostic] = []
    candidates: list[tuple[Path, str]] = []
    roots = _workspace_roots(project_cwd)
    repo_root = roots[-1] if roots else None

    def scan_plugins_dir(pdir: Path, origin: str):
        if not pdir.is_dir():
            return
        try:
            candidates.extend((p, origin) for p in sorted(pdir.iterdir()) if p.is_dir() and not p.name.startswith('.'))
        except OSError as exc:
            diagnostics.append(Diagnostic('plugins', str(pdir), f'not readable: {type(exc).__name__}'))

    if agy_home is not None:
        scan_plugins_dir(agy_home / 'plugins', 'global')
        if (agy_home / 'plugins.json').is_file():
            candidates.extend((p, 'global') for p in _expand_manifest_items(agy_home / 'plugins.json', agy_home, repo_root, 'plugins', diagnostics))

    for root in roots:
        for dot in _dot_agent_dirs(root):
            scan_plugins_dir(dot / 'plugins', 'workspace')
            if (dot / 'plugins.json').is_file():
                candidates.extend((p, 'workspace') for p in _expand_manifest_items(dot / 'plugins.json', root, repo_root, 'plugins', diagnostics))

    plugin_state = user_cfg.get('plugins') if isinstance(user_cfg.get('plugins'), dict) else {}
    plugin_root = Path(__file__).resolve().parent.parent.resolve()
    plugins: list[dict] = []
    seen_real: set[Path] = set()
    seen_names: set[str] = set()

    for directory, origin in candidates:
        real = directory.resolve()
        if real in seen_real:
            continue
        if _is_builtin_plugin(real):
            diagnostics.append(Diagnostic('plugins', directory.name, 'excluded: AGY builtin plugin'))
            continue
        manifest = _read_plugin_manifest(real, diagnostics)
        if manifest is None:
            continue
        dir_name = directory.name
        name = manifest.get('name') if isinstance(manifest.get('name'), str) and manifest.get('name').strip() else dir_name
        if real == plugin_root or name == 'subagent-pi':
            diagnostics.append(Diagnostic('plugins', dir_name, 'excluded: subagent-pi management plugin (recursion guard)'))
            continue
        state_entry = plugin_state.get(dir_name)
        enabled = state_entry['enabled'] if isinstance(state_entry, dict) and isinstance(state_entry.get('enabled'), bool) else not bool(manifest.get('disabled', False))
        if not enabled:
            diagnostics.append(Diagnostic('plugins', dir_name, 'disabled in AGY plugin config'))
            continue
        if name in seen_names:
            diagnostics.append(Diagnostic('plugins', dir_name, f'duplicate plugin name {name!r}; earlier discovery wins'))
            continue
        if len(plugins) >= MAX_PLUGIN_COUNT:
            diagnostics.append(Diagnostic('plugins', dir_name, 'plugin limit exceeded; remaining AGY plugins skipped'))
            continue
        seen_real.add(real)
        seen_names.add(name)
        plugins.append({'dir': dir_name, 'name': name, 'path': real, 'manifest': manifest, 'origin': origin})
    return plugins, diagnostics


def _plugin_skill_dirs(plugin: dict) -> list[Path]:
    root = plugin['path']
    raw = plugin['manifest'].get('skills')
    if isinstance(raw, str) and raw.strip():
        entries = [raw]
    elif isinstance(raw, list):
        entries = [x for x in raw if isinstance(x, str) and x.strip()]
    else:
        entries = ['skills']
    return [p for rel in entries if (p := (root / rel).resolve()).is_dir() and p.is_relative_to(root)]


def collect_agy_skills(agy_home: Path | None, user_cfg: dict, project_cwd: str | None,
                       existing_skill_paths: list[str],
                       plugins: list[dict] | None = None) -> tuple[list[str], list[Diagnostic]]:
    """Collect managed-child skills from profile, workspace .agents/skills + skills.json,
    <agy_home>/skills + skills.json, and enabled user plugins (never builtin plugins or rules)."""
    from .inheritance import MANAGEMENT_SKILL_NAMES, MAX_MANAGED_SKILLS, _skill_name

    diagnostics: list[Diagnostic] = []
    selected: list[str] = []
    by_real: set[Path] = set()
    by_name: dict[str, str] = {}
    plugin_root = Path(__file__).resolve().parent.parent.resolve()

    for raw_path in existing_skill_paths:
        selected.append(raw_path)
        real = Path(raw_path).resolve()
        by_real.add(real)
        name = _skill_name(real / 'SKILL.md') if real.is_dir() else None
        if name:
            by_name.setdefault(name, raw_path)

    if plugins is None:
        plugins, pdiag = discover_agy_plugins(agy_home, user_cfg, project_cwd)
        diagnostics.extend(pdiag)

    skill_entries: list[Path] = []
    roots = _workspace_roots(project_cwd)
    repo_root = roots[-1] if roots else None

    def scan_dir(directory: Path):
        if not directory.is_dir():
            return
        try:
            skill_entries.extend(sorted(p for p in directory.iterdir() if p.is_dir() and not p.name.startswith('.')))
        except OSError as exc:
            diagnostics.append(Diagnostic('skills', str(directory), f'not readable: {type(exc).__name__}'))

    for root in roots:
        for dot in _dot_agent_dirs(root):
            scan_dir(dot / 'skills')
            if (dot / 'skills.json').is_file():
                skill_entries.extend(_expand_manifest_items(dot / 'skills.json', root, repo_root, 'skills', diagnostics))

    if agy_home is not None:
        scan_dir(agy_home / 'skills')
        if (agy_home / 'skills.json').is_file():
            skill_entries.extend(_expand_manifest_items(agy_home / 'skills.json', agy_home, repo_root, 'skills', diagnostics))

    for plugin in plugins:
        for sdir in _plugin_skill_dirs(plugin):
            scan_dir(sdir)

    count = 0
    for entry in skill_entries:
        skill_md = entry / 'SKILL.md'
        if not skill_md.is_file():
            continue
        real = entry.resolve()
        if real in by_real:
            continue
        label = entry.name
        name = _skill_name(skill_md)
        if real.is_relative_to(plugin_root) or (name and name in MANAGEMENT_SKILL_NAMES):
            diagnostics.append(Diagnostic('skills', label, 'excluded: subagent-pi management skill (recursion guard)'))
            continue
        if name and name in by_name:
            diagnostics.append(Diagnostic('skills', label,
                                          f'name conflict with {by_name[name]}; refusing ambiguous skill name {name!r}'))
            continue
        if count >= MAX_MANAGED_SKILLS:
            diagnostics.append(Diagnostic('skills', label, 'skill limit exceeded; remaining AGY skills skipped'))
            continue
        selected.append(str(real))
        by_real.add(real)
        if name:
            by_name[name] = str(real)
        count += 1
    return selected, diagnostics


def _expand_checked(value: str, label: str, plugin_root: Path | None, plugin_data: Path | None) -> str:
    if plugin_root is not None:
        value = value.replace('${PLUGIN_ROOT}', str(plugin_root))
    if plugin_data is not None:
        value = value.replace('${PLUGIN_DATA}', str(plugin_data))
    if UNEXPANDED_VAR_RE.search(value):
        raise ValueError(f'{label} contains unexpanded AGY variable placeholder')
    return value


def _str_list(server: dict, key: str) -> list[str] | None:
    value = server.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f'{key} must be a list of tool names')
    return sorted(set(value))


def _parse_single_agy_server(name: str, server: dict, anchor_dir: Path,
                             plugin_root: Path | None, plugin_data: Path | None,
                             protocol_mode: str, diagnostics: list[Diagnostic]) -> dict:
    is_http = isinstance(server, dict) and ('url' in server or 'serverUrl' in server)
    transport = 'http' if is_http else 'stdio'

    def failed(reason: str) -> dict:
        diagnostics.append(Diagnostic('mcp', name, f'disabled: {reason}'))
        return {'name': name, 'transport': transport, 'required': False, 'disposition': 'failed', 'reasons': [reason]}

    if not isinstance(server, dict):
        return failed('server entry is not an object')
    if server.get('disabled') is True:
        diagnostics.append(Diagnostic('mcp', name, 'disabled in AGY mcp_config.json'))
        return {'name': name, 'transport': transport, 'required': False, 'disposition': 'disabled', 'reasons': ['disabled in AGY mcp_config.json']}

    unknown = set(server) - (AGY_HTTP_KEYS if is_http else AGY_STDIO_KEYS)
    if unknown:
        return failed(f'unsupported AGY MCP config keys affecting execution or auth: {sorted(unknown)}')

    unsupported = [f for f in server if AGY_MCP_FIELD_COMPAT[f][0] == 'explicitly_unsupported']
    if unsupported:
        return failed('; '.join(f'{f}: {AGY_MCP_FIELD_COMPAT[f][1]}' for f in unsupported))

    for f in server:
        if AGY_MCP_FIELD_COMPAT[f][0] == 'accepted_no_effect':
            diagnostics.append(Diagnostic('mcp', name, f'{f}: {AGY_MCP_FIELD_COMPAT[f][1]}'))

    startup_timeout, tool_timeout = 30.0, 180.0
    tsec = server.get('timeoutSeconds')
    if tsec is not None:
        if isinstance(tsec, bool) or not isinstance(tsec, (int, float)):
            diagnostics.append(Diagnostic('mcp', name, 'invalid timeoutSeconds; using defaults'))
        elif tsec < 0:
            tool_timeout = 3600.0
            diagnostics.append(Diagnostic('mcp', name, 'timeoutSeconds < 0 mapped to child cap 3600s'))
        elif tsec > 0:
            startup_timeout, tool_timeout = min(float(tsec), 300.0), min(float(tsec), 3600.0)

    try:
        allowed_tools = _str_list(server, 'enabledTools')
        disabled_tools = _str_list(server, 'disabledTools') or []
        entry: dict = {
            'name': name, 'transport': transport, 'required': False, 'disposition': 'ok', 'reasons': [],
            'approval_default': 'confirm', 'tool_approval': {}, 'disabled_tools': disabled_tools,
            'allowed_tools': allowed_tools, 'tool_output_limits': {},
            'startup_timeout_sec': startup_timeout, 'tool_timeout_sec': tool_timeout,
        }
        if is_http:
            url = server.get('url') if 'url' in server else server.get('serverUrl')
            if not isinstance(url, str) or not url.startswith(('http://', 'https://')):
                raise ValueError('url/serverUrl must be http(s)')
            url = _expand_checked(url, 'url', None, None)
            headers = server.get('headers') or {}
            if not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()):
                raise ValueError('headers must map strings to strings')
            checked_headers = {hk: _expand_checked(hv, f'header {hk}', None, None) for hk, hv in headers.items()}
            entry.update(
                protocol_mode=protocol_mode if protocol_mode in ('auto', 'legacy_2025_06_18', 'modern_2026_07_28') else 'auto',
                url=url, headers=checked_headers, static_headers=dict(checked_headers),
                env_header_names={}, bearer_token_env_var=None,
            )
            return entry

        command = server.get('command')
        if not isinstance(command, str) or not command.strip():
            raise ValueError('missing command')
        command = _expand_checked(command, 'command', plugin_root, plugin_data)
        raw_args = server.get('args', [])
        if not isinstance(raw_args, list) or any(not isinstance(a, str) for a in raw_args):
            raise ValueError('args must be a list of strings')
        args = [_expand_checked(a, 'args', plugin_root, plugin_data) for a in raw_args]
        raw_env = server.get('env') or {}
        if not isinstance(raw_env, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in raw_env.items()):
            raise ValueError('env must map strings to strings')
        env = {}
        if plugin_root is not None:
            env['PLUGIN_ROOT'] = str(plugin_root)
        if plugin_data is not None:
            env['PLUGIN_DATA'] = str(plugin_data)
        for ek, ev in raw_env.items():
            env[ek] = _expand_checked(ev, f'env {ek}', plugin_root, plugin_data)
        cwd = server.get('cwd')
        if cwd is not None:
            if not isinstance(cwd, str) or not cwd.strip():
                raise ValueError('cwd must be a path string')
            cwd_path = Path(_expand_checked(cwd, 'cwd', plugin_root, plugin_data)).expanduser()
            cwd = str(cwd_path if cwd_path.is_absolute() else (anchor_dir / cwd_path).resolve())
        entry.update(
            protocol_mode='legacy_2025_06_18', command=command, args=args,
            env=env, static_env=dict(env), env_var_names=[], cwd=cwd,
        )
        if _is_self_server(entry, anchor_dir):
            raise ValueError('subagent-pi management server (recursion guard)')
        return entry
    except ValueError as exc:
        return failed(str(exc))


def parse_agy_mcp_servers(agy_home: Path | None, user_cfg: dict, project_cwd: str | None,
                          protocol_mode: str = 'auto',
                          plugins: list[dict] | None = None) -> tuple[list[dict], list[Diagnostic]]:
    """Parse global <agy_home>/mcp_config.json and enabled user plugin mcp_config.json files."""
    diagnostics: list[Diagnostic] = []
    servers: list[dict] = []
    seen_names: set[str] = set()

    if plugins is None:
        plugins, pdiag = discover_agy_plugins(agy_home, user_cfg, project_cwd)
        diagnostics.extend(pdiag)

    def ingest_file(config_path: Path, anchor_dir: Path, prefix: str | None,
                    plugin_root: Path | None, plugin_data: Path | None):
        if not config_path.is_file():
            return
        try:
            raw = load_jsonc(config_path)
        except AgentError as exc:
            diagnostics.append(Diagnostic('mcp', str(config_path), exc.message))
            return
        table = raw.get('mcpServers')
        if table is None:
            return
        if not isinstance(table, dict):
            diagnostics.append(Diagnostic('mcp', str(config_path), 'mcpServers is not an object; ignored'))
            return
        for key, server in table.items():
            if not isinstance(key, str) or not key.strip():
                continue
            full_name = f'{prefix}_{key}' if prefix else key
            if full_name in seen_names:
                diagnostics.append(Diagnostic('mcp', full_name, 'duplicate AGY MCP server name; earlier definition wins'))
                continue
            if len([s for s in servers if s['disposition'] == 'ok']) >= MAX_MCP_SERVERS:
                diagnostics.append(Diagnostic('mcp', full_name, 'disabled: server limit exceeded'))
                servers.append({'name': full_name, 'transport': 'http' if isinstance(server, dict) and ('url' in server or 'serverUrl' in server) else 'stdio',
                                'required': False, 'disposition': 'failed', 'reasons': ['server limit exceeded']})
                seen_names.add(full_name)
                continue
            servers.append(_parse_single_agy_server(full_name, server, anchor_dir, plugin_root, plugin_data, protocol_mode, diagnostics))
            seen_names.add(full_name)

    if agy_home is not None:
        ingest_file(agy_home / 'mcp_config.json', agy_home, None, None, None)

    data_root = (agy_home.parent / 'antigravity' / 'plugin_data') if agy_home is not None else (Path.home() / '.gemini' / 'antigravity' / 'plugin_data')
    for plugin in plugins:
        cfg_file = plugin['path'] / 'mcp_config.json'
        if plugin.get('origin') == 'workspace':
            if cfg_file.is_file():
                diagnostics.append(Diagnostic('mcp', plugin['dir'], 'excluded: workspace plugin MCP servers are not inherited without host approval'))
            continue
        ingest_file(cfg_file, plugin['path'], plugin['dir'], plugin['path'], data_root / plugin['dir'])

    return servers, diagnostics
