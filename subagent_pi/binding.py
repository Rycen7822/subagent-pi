"""Scope binding: child environment, host source pointer (Codex or AGY) and the
inheritance plan rebuilt at every boot. Values resolve here; only base keys persist."""
from __future__ import annotations
import json
from pathlib import Path

from .agy_config import (AGY_MCP_BASELINE, collect_agy_skills, discover_agy_plugins,
                         parse_agy_mcp_servers, read_agy_config, resolve_agy_home)
from .common import AgentError, BASE_ENV_KEYS, PROXY_ENV_KEYS, dumps, text
from .inheritance import (collect_skills, read_codex_config, referenced_env_names,
                          resolve_codex_home, resolve_host_source)
from .mcp_config import (CODEX_MCP_BASELINE, SERVER_POLICY_KEYS, SERVER_RESOLVED_KEYS, Diagnostic,
    parse_mcp_servers, read_access_diagnostics, resolve_environment)

class ScopeBindings:
    def __init__(self, store, config):
        self.store = store
        self.config = config
        self.scope_env = {}  # bound secrets stay in memory

    def child_env(self, sid, spec):
        """Base environment for the guard/Pi child, built from the scope's bound
        snapshot — never a copy of the daemon's environ. Env-based model auth
        requires explicitly configured names (inheritance.child_env); profile env
        values come from the current config, never from the persisted copy.
        A daemon restart drops the in-memory snapshot, so the non-secret base keys
        reload from the ledger; other bound values stay gone until a rebind."""
        snapshot = {**self.persisted_base_env(sid), **self.scope_env.get(sid, {})}
        inh = self.config['inheritance']
        allowed = set(BASE_ENV_KEYS) | {k for k in inh.get('child_env', []) if isinstance(k, str)}
        env = {k: v for k, v in snapshot.items() if k in allowed and isinstance(v, str)}
        profile = self.config['profiles'].get(spec.get('profile'), {}) if isinstance(self.config['profiles'], dict) else {}
        penv = profile.get('env', {}) if isinstance(profile, dict) else {}
        if isinstance(penv, dict):
            env.update({k: v for k, v in penv.items() if isinstance(k, str) and isinstance(v, str)})
        env['PI_AGENTS_MANAGED_CHILD'] = '1'
        return env

    @staticmethod
    def _persistable_base(key: str, value) -> bool:
        if key not in BASE_ENV_KEYS or not isinstance(value, str):
            return False
        if key in PROXY_ENV_KEYS and key not in ('NO_PROXY', 'no_proxy') and '@' in value:
            return False
        return True

    def persisted_base_env(self, sid):
        """Base keys (PATH/HOME/unauthenticated proxies/...) survive a restart
        because they are not secrets; they are stored per scope so a respawned
        worker can still find its interpreter and proxy. Everything else stays in memory."""
        row = self.store.one('SELECT base_env FROM scopes WHERE id=?', (sid,))
        if not row or not row['base_env']:
            return {}
        try:
            value = json.loads(row['base_env'])
        except ValueError:
            return {}
        if not isinstance(value, dict):
            return {}
        return {k: v for k, v in value.items() if self._persistable_base(k, v)}

    def remember_base_env(self, sid, snapshot):
        base = {k: v for k, v in snapshot.items() if self._persistable_base(k, v)}
        self.store.execute('UPDATE scopes SET base_env=? WHERE id=?', (dumps(base) if base else None, sid))

    def _resolve_explicit_dir(self, p, key):
        raw = p.get(key)
        if raw is None:
            return None
        resolved = str(Path(text(raw, key, 4096)).expanduser().resolve())
        if not Path(resolved).is_dir():
            raise AgentError('invalid_cwd', f'{key} must be an existing directory')
        return resolved

    def bind_scope_source(self, sid, p, source):
        """Bind a scope in two independent layers: layer 1 (always) the worker base
        environment from the opening client plus authorized child_env names — a
        child must find its interpreter whether or not host inheritance is on;
        layer 2 (master switch on) the host source pointer (Codex or AGY). Secrets
        stay in memory in both layers."""
        inh=self.config['inheritance']
        scope=self.store.scope(sid)
        env = source.get('env') if isinstance(source,dict) else None
        master_enabled = bool(inh.get('enabled',True))
        explicit_host = p.get('host_source')
        if explicit_host is not None and explicit_host not in ('auto','codex','agy'):
            raise AgentError('invalid_argument','host_source must be auto, codex or agy')
        explicit_codex = self._resolve_explicit_dir(p, 'codex_home')
        explicit_agy = self._resolve_explicit_dir(p, 'agy_home')
        if explicit_codex and explicit_agy:
            raise AgentError('invalid_argument','Specify at most one of codex_home or agy_home')
        if (explicit_host == 'codex' and explicit_agy) or (explicit_host == 'agy' and explicit_codex):
            raise AgentError('invalid_argument','Host home parameter does not match host_source')

        rebind = any(p.get(k) is not None for k in ('host_source','codex_home','agy_home','inheritance'))
        host = None
        codex_home, codex_mode = scope['codex_home'], scope['codex_source']
        agy_home, agy_mode = scope.get('agy_home'), scope.get('agy_source')
        source_host = scope.get('source_host')
        resolved_codex_home = None

        if master_enabled:
            inferred_explicit = explicit_host if explicit_host in ('codex','agy') else ('agy' if explicit_agy else ('codex' if explicit_codex else None))
            host = resolve_host_source(inh, explicit_host=inferred_explicit, source_host=(source or {}).get('host') if isinstance(source,dict) else None)
            stored_host = scope.get('source_host') or ('codex' if (scope['codex_home'] or scope['codex_source']) else None)
            if stored_host and stored_host != host and not rebind:
                raise AgentError('inheritance_source_conflict',
                    f'Scope is bound to {stored_host} source; rebind explicitly with host_source, codex_home, agy_home or inheritance parameters')
            source_host = host
            if host == 'agy':
                home, mode = resolve_agy_home({**inh,'agy_home':explicit_agy or inh.get('agy_home')}, env)
                if scope.get('agy_home') and home and Path(scope['agy_home'])!=Path(home) and not rebind:
                    raise AgentError('inheritance_source_conflict',
                        f'Scope is bound to agy source {scope["agy_home"]}; rebind explicitly with agy_home, host_source or inheritance parameters')
                if home is not None or rebind:
                    agy_home, agy_mode = (str(home), mode) if home else (None, None)
                if rebind and stored_host == 'codex':
                    codex_home, codex_mode = None, None
            else:
                home, mode = resolve_codex_home({**inh,'codex_home':explicit_codex or inh.get('codex_home')}, env)
                resolved_codex_home = home
                if scope['codex_home'] and home and Path(scope['codex_home'])!=Path(home) and not rebind:
                    raise AgentError('inheritance_source_conflict',
                        f'Scope is bound to codex source {scope["codex_home"]}; rebind explicitly with codex_home or inheritance parameters')
                if home is not None or (rebind and stored_host == 'agy'):
                    codex_home, codex_mode = (str(home), mode) if home else (None, None)
                if rebind and stored_host == 'agy':
                    agy_home, agy_mode = None, None

        # A credential refresh must not silently flip the per-scope switch.
        enabled=bool(scope['inheritance'])
        if p.get('inheritance') is False: enabled=False
        elif p.get('inheritance') is True: enabled=True
        # Layer-2 fields stay untouched while the master switch is off, so
        # re-enabling later does not find them clobbered by a disabled-era rebind.
        self.store.execute(
            'UPDATE scopes SET codex_home=?,codex_source=?,source_host=?,agy_home=?,agy_source=?,inheritance=? WHERE id=?',
            (codex_home if master_enabled else scope['codex_home'],
             codex_mode if master_enabled else scope['codex_source'],
             source_host if master_enabled else scope.get('source_host'),
             agy_home if master_enabled else scope.get('agy_home'),
             agy_mode if master_enabled else scope.get('agy_source'),
             1 if enabled else 0, sid))
        if env is not None:
            names=set(BASE_ENV_KEYS) | {k for k in inh.get('child_env',[]) if isinstance(k,str)}
            if master_enabled and host == 'agy':
                names.add('ANTIGRAVITY_CONFIG_DIR')
            elif master_enabled and resolved_codex_home is not None:
                try:
                    servers,_=parse_mcp_servers(resolved_codex_home,read_codex_config(resolved_codex_home))
                    names |= referenced_env_names(servers)
                except AgentError:
                    pass
            # Minimal per-scope snapshot: referenced names only. Secrets stay in
            # memory; only the non-secret base keys are persisted for restarts.
            self.scope_env[sid]={k:v for k,v in env.items() if k in names}
            self.remember_base_env(sid, self.scope_env[sid])

    def _scope_host(self, scope) -> str:
        stored = scope.get('source_host')
        if stored in ('codex', 'agy'):
            return stored
        if scope.get('agy_home') or scope.get('agy_source'):
            return 'agy'
        if scope.get('codex_home') or scope.get('codex_source'):
            return 'codex'
        return resolve_host_source(self.config['inheritance'])

    def inheritance_plan(self, a, spec, generation):
        """Recompute managed-child inheritance from the original sources at boot.
        The persisted launch argv is never touched; secrets resolve into the pipe
        payload only, diagnostics carry names, never values."""
        inh = self.config['inheritance']
        empty = {'argv': [], 'payload': None, 'diagnostics': [], 'bridge': False, 'servers': [], 'skills': []}
        if not inh.get('enabled'):
            return {**empty, 'reason': 'inheritance disabled by config'}
        scope = self.store.scope(a['scope'])
        if not scope['inheritance']:
            return {**empty, 'reason': 'inheritance disabled for this scope'}
        source_env = self.scope_env.get(a['scope'])
        host = self._scope_host(scope)
        existing_skills = [spec['argv'][i + 1] for i, flag in enumerate(spec['argv']) if flag == '--skill']
        skill_paths, skill_diag = [], []
        servers, mcp_diag = [], []
        extra_diag: list[Diagnostic] = []

        if host == 'agy':
            if scope.get('agy_home'):
                agy_home, mode = Path(scope['agy_home']), scope.get('agy_source') or 'scope_env'
            elif source_env and isinstance(source_env.get('ANTIGRAVITY_CONFIG_DIR'), str) and source_env['ANTIGRAVITY_CONFIG_DIR'].strip():
                agy_home, mode = resolve_agy_home(inh, source_env)
            elif scope.get('agy_source') and scope.get('agy_source') != 'user_default':
                raise AgentError('inheritance_source_unbound',
                                 'Scope lost its agy source binding after a daemon restart; the owning client must re-open the scope')
            else:
                agy_home, mode = resolve_agy_home(inh, source_env)
            if agy_home is None:
                extra_diag.append(Diagnostic('source', 'agy_home', 'no agy config directory found'))
            user_cfg = read_agy_config(agy_home)
            plugins, plugin_diag = discover_agy_plugins(agy_home, user_cfg, scope['cwd'])
            extra_diag.extend(plugin_diag)
            if inh.get('skills', True):
                skill_paths, skill_diag = collect_agy_skills(agy_home, user_cfg, scope['cwd'], existing_skills, plugins=plugins)
            if inh.get('mcp', True):
                servers, mcp_diag = parse_agy_mcp_servers(agy_home, user_cfg, scope['cwd'], inh.get('mcp_protocol_mode', 'auto'), plugins=plugins)
                mcp_diag += read_access_diagnostics(servers, spec['access'])
            source = {'host': 'agy', 'agy_home': str(agy_home) if agy_home else None, 'mode': mode}
        else:
            if scope['codex_home']:
                codex_home, mode = Path(scope['codex_home']), scope['codex_source'] or 'scope_env'
            elif source_env and isinstance(source_env.get('CODEX_HOME'), str) and source_env['CODEX_HOME'].strip():
                codex_home, mode = resolve_codex_home(inh, source_env)
            elif scope['codex_source']:
                # A restart wiped the snapshot: never fall back to another Codex home
                # (e.g. the daemon user's ~/.codex); demand an explicit rebind.
                raise AgentError('inheritance_source_unbound',
                                 'Scope lost its codex source binding after a daemon restart; the owning client must re-open the scope')
            else:
                codex_home, mode = resolve_codex_home(inh, source_env)
            if codex_home is None:
                extra_diag.append(Diagnostic('source', 'codex_home', 'no codex source directory found'))
                raw = {}
            else:
                raw = read_codex_config(codex_home)
            if inh.get('skills', True):
                skill_paths, skill_diag = collect_skills(codex_home, raw, a['cwd'], existing_skills)
            if inh.get('mcp', True) and codex_home is not None:
                servers, mcp_diag = parse_mcp_servers(codex_home, raw, inh.get('mcp_protocol_mode', 'auto'))
                servers, env_diag = resolve_environment(servers, source_env or {})
                mcp_diag += env_diag
                mcp_diag += read_access_diagnostics(servers, spec['access'])
            source = {'host': 'codex', 'codex_home': str(codex_home) if codex_home else None, 'mode': mode}

        required_broken = [s['name'] for s in servers if s.get('required') and s.get('disposition') != 'ok']
        if required_broken:
            raise AgentError('inheritance_required_server_failed',
                             'required MCP server(s) cannot start: ' + ', '.join(sorted(required_broken)))
        usable = [s for s in servers if s.get('disposition') == 'ok']
        diagnostics = [d.as_dict() for d in extra_diag + skill_diag + mcp_diag]
        argv = []
        inherited_skills = [p for p in skill_paths if p not in existing_skills]
        for path in inherited_skills:
            argv += ['--skill', path]
        bridge_path = Path(__file__).resolve().parent.parent / 'extensions' / 'codex-mcp-bridge.ts'
        load_bridge = bool(inh.get('mcp', True) and usable and bridge_path.exists())
        payload = None
        if load_bridge:
            argv += ['--extension', str(bridge_path)]
            internal = (*SERVER_RESOLVED_KEYS, *SERVER_POLICY_KEYS)
            payload = {'v': 1,
                       'agent': {'id': a['id'], 'access': spec['access'], 'generation': generation},
                       'source': source,
                       'mcp': {'servers': [{k: v for k, v in s.items() if k not in internal} for s in usable]}}
        plan = {'argv': argv, 'payload': payload, 'diagnostics': diagnostics,
                'bridge': load_bridge, 'servers': [s['name'] for s in usable], 'source': source,
                'skills': inherited_skills}
        if not inherited_skills and not usable and ((host == 'codex' and source['codex_home'] is None) or (host == 'agy' and source['agy_home'] is None)):
            plan['reason'] = 'no source'
        return plan

    def doctor(self):
        inh=self.config['inheritance']
        report={'baseline':CODEX_MCP_BASELINE,
                'agy_baseline':AGY_MCP_BASELINE,
                'config':{k:inh.get(k) for k in ('enabled','skills','mcp','host_source','codex_home','agy_home','mcp_protocol_mode')},'scopes':[],
                'note':'Environment variable and header values are never shown; only names and sources.'}
        for s in self.store.all('SELECT * FROM scopes ORDER BY created DESC LIMIT 100'):
            host=self._scope_host(s)
            entry={'scope':s['id'],'label':s['label'],'cwd':s['cwd'],
                   'inheritance_enabled':bool(s['inheritance']) and bool(inh.get('enabled',True)),
                   'source_host':host,
                   'codex_home':s['codex_home'],'agy_home':s.get('agy_home'),
                   'source_mode':s.get('agy_source') if host=='agy' else s['codex_source'],
                   'bound_env_names':sorted(self.scope_env.get(s['id'],{}))}
            if inh.get('enabled') and s['inheritance']:
                if host=='agy':
                    agy_home=Path(s['agy_home']) if s.get('agy_home') else None
                    try:
                        user_cfg=read_agy_config(agy_home)
                        plugins,pdiag=discover_agy_plugins(agy_home,user_cfg,s['cwd'])
                        skills,skill_diag=collect_agy_skills(agy_home,user_cfg,s['cwd'],[],plugins=plugins)
                        servers,mcp_diag=parse_agy_mcp_servers(agy_home,user_cfg,s['cwd'],inh.get('mcp_protocol_mode','auto'),plugins=plugins)
                        entry.update(
                            inherited_plugins=[{'dir':p['dir'],'name':p['name'],'path':str(p['path'])} for p in plugins],
                            inherited_skills=[{'path':path,'name':Path(path).name} for path in skills],
                            mcp_servers=[{'name':x['name'],'transport':x['transport'],
                                          'disposition':x.get('disposition'),'required':x.get('required',False),
                                          'reasons':x.get('reasons',[])} for x in servers],
                            diagnostics=[d.as_dict() for d in pdiag+skill_diag+mcp_diag])
                    except AgentError as exc:
                        entry['error']=exc.as_dict()
                elif s['codex_home']:
                    home=Path(s['codex_home'])
                    try:
                        raw=read_codex_config(home)
                        skills,skill_diag=collect_skills(home,raw,s['cwd'],[])
                        servers,mcp_diag=parse_mcp_servers(home,raw)
                        try:
                            servers,env_diag=resolve_environment(servers,self.scope_env.get(s['id'],{}))
                            mcp_diag+=env_diag
                        except AgentError as exc:
                            mcp_diag.append(Diagnostic('mcp','required',exc.message))
                        entry.update(inherited_skills=[{'path':path,'name':Path(path).name} for path in skills],
                                     mcp_servers=[{'name':x['name'],'transport':x['transport'],
                                                   'disposition':x.get('disposition'),'required':x.get('required',False),
                                                   'reasons':x.get('reasons',[])} for x in servers],
                                     diagnostics=[d.as_dict() for d in skill_diag+mcp_diag])
                    except AgentError as exc:
                        entry['error']=exc.as_dict()
            report['scopes'].append(entry)
        return report
