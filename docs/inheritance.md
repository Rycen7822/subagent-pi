# Host inheritance for managed children (Codex & Antigravity)

Managed children boot a private Pi SDK session, load Pi's own ambient resources, and layer selected host skills and MCP servers (Codex or Antigravity, resolved per scope) without modifying Pi or host config files.

## Configuration and source binding

```toml
# <state-home>/config.toml
[inheritance]
enabled = true
skills = true
mcp = true
host_source = "auto"        # auto (match calling host) | codex | agy
mcp_protocol_mode = "auto"
child_env = []              # explicitly authorized environment variable names
# codex_home = "/abs/path"
# agy_home = "/abs/path"

[profiles.reader]
ambient_extensions = true
ambient_skills = true
tools = ["read", "grep", "find", "ls"]
```

- **Host resolution precedence**: explicit `host_source` / `codex_home` / `agy_home` → `[inheritance].host_source` → calling MCP adapter (`--host agy` vs Codex) → default `codex`. Both client-side env capture (`scope_source_snapshot`) and daemon binding (`bind_scope_source`) apply the same precedence.
- **Home resolution**:
  - Codex: explicit `codex_home` → `CODEX_HOME` → `~/.codex`.
  - Antigravity (AGY): explicit `agy_home` → `ANTIGRAVITY_CONFIG_DIR` → `~/.gemini/config`.
- Explicit missing directories fail closed. When a default global directory is absent, workspace `.agents/skills` (and AGY workspace manifests) are still collected.
- Each scope persists its host type, source path, and mode (SQLite schema v8). Conflicting sources require an explicit rebind (`host_source`, `codex_home`, `agy_home`, or `inheritance`). Run `subagent-pi doctor --inheritance` for diagnostics (names and sources only, never secret values).

## Pi resources and built-in tools

- Pi ambient extensions, packages, skills, prompts, themes, and settings load by default (`ambient_extensions` / `ambient_skills` act as opt-out switches).
- Managed children disable Pi's project context walk and load only Pi's global context file plus `<scope cwd>/SUBAGENT-PI.md`, re-read on each new boot or respawn.
- `PI_CODING_AGENT_DIR` follows the opening client's environment (overridable via `[profiles.<name>.env]`).
- Profile `tools` restricts only Pi's built-in tools via `extensions/managed-surface.ts` (`sourceInfo.path = "<builtin:NAME>"`), verified on `session_start` without removing extension tools that shadow built-in names. `access=read` narrows controlled built-ins and inherited MCP visibility; it is a tool policy, not an OS sandbox.

## Codex inheritance

### Skills

Sources: profile paths, project `.agents/skills`, and `<codex_home>/skills/*/SKILL.md` (referenced in place, max 64 new skills):

- Deduplicates resolved paths (including symlinks) and honors `[[skills.config]]` entries with `enabled = false`.
- Excludes this plugin's management skill (recursion guard) and skips ambiguous declared-name collisions with diagnostics.
- Pi resolves collisions with its own skills (Pi wins); boot records the outcome in `inheritance_skills`. Codex-specific `agents/` metadata is diagnosed and not enforced.

### MCP bridge (`codex_mcp`)

Reads `[mcp_servers.*]` from `<codex_home>/config.toml` and exposes one sequential `codex_mcp` tool with actions `list`, `describe`, and `call` (addressed by `(server, tool)`).

- **Policy**: deny rules and `enabled_tools` shrink visibility. Write children apply per-tool then server approval (default `confirm`; `writes` degrades to `confirm`). Read children expose only `readOnlyHint: true` tools and confirm every call via `pi_answer_agent`.
- **Field compatibility (`subagent_pi/mcp_config.py:MCP_FIELD_COMPAT`)**: unknown fields fail closed.

| Fields | Handling |
| --- | --- |
| `command`, `args`, `cwd`, `env`, `env_vars` | Stdio; local env refs only. Relative `cwd` anchors to `codex_home`. |
| `url`, `http_headers`, `env_http_headers`, `bearer_token_env_var`, `auth="bearer"` | Streamable HTTP with static or scope-bound credentials. |
| `startup_timeout_sec`, `startup_timeout_ms`, `tool_timeout_sec` | Seconds take precedence over ms; defaults 10s / 60s. |
| `enabled`, `required`, `enabled_tools`, `disabled_tools`, approval fields | Availability, eager readiness, visibility, and confirmation. |
| `tools.<name>.output_token_limit` | Tightens UTF-8 output budget (`limit * 4` bytes, capped at 256 KiB). |
| `supports_parallel_tool_calls`, `name` | Recorded as no-effect hints (calls remain serialized). |
| `environment_id` | Absent or `"local"` accepted; remote rejected. |
| `http_headers_helper`, `experimental_environment`, `omit_tools_from`, `scopes`, `oauth`, `oauth_resource` | Unsupported; excluded with diagnostics (required servers block boot). |

### Transport contracts

- HTTP supports `auto`, `legacy_2025_06_18`, and `modern_2026_07_28`. Stdio defaults to legacy and opts into modern via client-side `env.CODEX_MCP_PROTOCOL_VERSION = "2026-07-28"` (stripped before spawn).
- Modern HTTP mirrors valid schema `x-mcp-header` arguments into `Mcp-Param-*` headers (encoding non-ASCII/control/edge-whitespace values as `=?base64?...?=`). Invalid plans disable only that tool.
- Redirects stay same-origin; JSON/SSE responses share one deadline; failed or cancelled `tools/call` operations are never retried automatically.

## Antigravity (AGY) inheritance

When a scope is bound to host `agy`, the bridge registers as **`agy_mcp`** and reads user/workspace Antigravity config in place (workspace discovery uses `scope['cwd']` so sibling worktrees match `doctor`):

- **Skills**: profile paths, workspace `.agents/skills` (and `.agent`/`_agents`/`_agent` up to the git root) plus `skills.json` manifests, global `<agy_home>/skills` + `<agy_home>/skills.json`, and enabled user plugins' `skills/` directories. Manifests support `entries`, `inherits`, `include_only`, and `exclude` with active-path cycle detection (reused manifests with different filters expand independently).
- **Plugins**: global `<agy_home>/plugins/*/` + `<agy_home>/plugins.json` take precedence over workspace `.agents/plugins/*/` + `plugins.json`. `<agy_home>/config.json` `plugins.<dir>.enabled` overrides `plugin.json`'s `disabled` flag. Built-in plugins (`/builtin/plugins/`) and `subagent-pi` itself are always excluded.
- **Rules**: AGY `rules/` are **not** inherited; managed children load only Pi's global context and `<scope cwd>/SUBAGENT-PI.md`.
- **MCP servers**: read from `<agy_home>/mcp_config.json` (JSONC) and enabled **global** user plugins' `mcp_config.json` (namespaced `<plugin_dir>_<server>`, expanding `${PLUGIN_ROOT}` and `${PLUGIN_DATA}`). Workspace checkout plugin `mcp_config.json` files are never auto-executed without host approval (excluded with a diagnostic). Approval defaults to `confirm`.
- **Fail-closed AGY MCP compatibility (`subagent_pi/agy_config.py`)**:
  - Mapped: `command`, `args`, `env`, `cwd`, `url`, `serverUrl`, `headers`, `disabled`, `enabledTools`, `disabledTools`, `timeoutSeconds`.
  - No-effect hints (diagnosed): `tools` (`eager`/`background`), `type`.
  - Unsupported (excluded with diagnostic): `oauth`, `authProviderType` (e.g. `google_credentials`), `variables`, and unexpanded `${...}` placeholders. Managed children never read `~/.gemini/antigravity/mcp_oauth_tokens.json`.
  - Recursion guards block `bin/subagent-pi`, `scripts/mcp-launcher.mjs`, and `-m subagent_pi`.

## Environment, readiness, and recovery

- Opening clients capture only non-secret base keys (`PATH`, `HOME`, `LANG`, `LC_ALL`, `TERM`, `TMPDIR`, `SHELL`, `USER`, `LOGNAME`, `PI_CODING_AGENT_DIR`, plus Windows OS locations), host source pointer (`CODEX_HOME` or `ANTIGRAVITY_CONFIG_DIR`), referenced Codex MCP vars, and explicit `inheritance.child_env` names.
- Secret values stay in daemon memory and the private bootstrap pipe (FD on Linux, single-use SID/Job-checked Named Pipe on Windows); they are never written to launch snapshots or diagnostics. After a daemon restart, scopes needing secret env refs must be reopened by the owning client.
- Required MCP servers initialize eagerly and report via a structured readiness receipt before any task starts; optional servers connect lazily. Living children keep their boot snapshot until closed and re-booted.
