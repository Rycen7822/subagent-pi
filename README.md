# Subagent Pi

**English** | [简体中文](README.zh-CN.md)

![Subagent Pi](assets/subagent-pi.gif)

Persistent local [Pi](https://github.com/earendil-works/pi) coding subagents for **Codex** and **Antigravity (AGY)**.

**MCP + thin Skill + CLI + on-demand local daemon. No hooks, no edits to Pi or host installs.**

## Highlights

- **Native dual-host support**: One Runtime and CLI serving both Codex (9 daily MCP tools, async wakeup via `codex queue`) and Antigravity (10 daily MCP tools, including native background wait `pi_wait_agent_background`).
- **Full lifecycle control**: Async spawn, in-run steering, follow-up tasks, bounded event inspection, cooperative soft interrupt, idle unload & automatic daemon shutdown (stops after closing the last agent or 5 minutes without work), and durable session resume.
- **Host-aware inheritance**: Preserves Pi's own configuration while inheriting Codex `~/.codex` (`codex_mcp` bridge) or AGY `~/.gemini/config` & enabled global user plugins (`agy_mcp` bridge).
- **Clean context boundaries**: Managed children read only Pi's global `AGENTS.md` and the scope directory's `SUBAGENT-PI.md`, never mixing in child-directory `AGENTS.md` or `CLAUDE.md`.
- **Zero build dependencies**: Pure Python 3.11+ stdlib, Node.js 22.19+, and stock Pi ≥1.7.0 public SDK. Runs natively on **Linux / WSL2 / Windows** (macOS not yet supported).

## Quick Install

Make sure Python 3.11+, Node.js 22.19+, and Pi ≥1.7.0 (plus Codex or Antigravity) are installed.

### Codex (Linux / WSL2)

```bash
python3 scripts/install.py --pi "$(command -v pi)" --register
export PATH="$HOME/.local/bin:$PATH"
subagent-pi doctor
```

Then open `/plugins` in Codex, install **Subagent Pi** from **Subagent Pi Local**, and start a new session.

### Codex (Windows PowerShell)

```powershell
python scripts/install.py --pi (Get-Command pi.cmd).Source --register
$env:Path = "$HOME\.local\bin;$env:Path"
subagent-pi.cmd doctor
```

See [Windows native setup](docs/getting-started.md#windows-原生安装) for details.

### Antigravity (AGY)

```bash
# Option 1: Install to ~/.gemini/config/plugins/subagent-pi + CLI (use --target both for Codex + AGY)
python3 scripts/install.py --target agy --pi "$(command -v pi)"
export PATH="$HOME/.local/bin:$PATH"
subagent-pi doctor

# Option 2: Install directly from the source directory (Linux / WSL2 / Windows)
agy plugin validate .
agy plugin install .
```

The AGY MCP server name is `subagent-pi_pi` (lazy loading, `timeoutSeconds: 3630`). To skip per-call approval prompts, add `mcp(subagent-pi_pi/*)` to your AGY permission rules.

## Usage

Delegate directly in Codex or Antigravity:

> Use Subagent Pi to spawn a read-only subagent in this repo to audit the cache invalidation logic. Continue other work and summarize once it finishes.

Or use the CLI directly (shares the same daemon and SQLite ledger as MCP):

```bash
# Check enabled models from Pi's settings.json
subagent-pi models

# Open a scope and spawn a subagent; keep the returned scope / agent_id / run_id
subagent-pi spawn --cwd /absolute/path/to/project --access read --name cache-review \
  --task 'Audit cache invalidation logic; report issues only, do not edit files' --request-id cache-review-1

# Inspect progress / steer mid-run / wait for completion
subagent-pi inspect AGENT_ID --scope SCOPE_ID
subagent-pi send-message AGENT_ID --scope SCOPE_ID --message 'Focus on index refresh paths first' --request-id cache-priority-1
subagent-pi wait RUN_ID --scope SCOPE_ID --timeout-seconds 3600

# Read results by name or search history
subagent-pi result --agent cache-review --scope SCOPE_ID
subagent-pi list --scope SCOPE_ID --query cache --limit 10
```

In a Codex terminal, you can also use the optional `subagent-pi codex` launcher (supports `-C /path`) to pre-bind a scope for the workspace.

## Capabilities

| Capability | Interface | Notes |
| --- | --- | --- |
| Async spawn | `pi_spawn_agent` / `spawn` | Explicit absolute `cwd`; defaults to write access, optional `access=read` |
| In-run messaging | `pi_send_message` / `send-message` | Native steering when active; persists to session without a model turn when idle |
| Follow-up work | `pi_followup_task` / `followup-task` | Joins current run when active; wakes parked sessions and starts a new run when idle |
| Waiting | `pi_wait_agent` / `pi_wait_agent_background` | `any` returns as each run settles, `all` waits for the full batch; AGY adds async background wait |
| Inspection | `pi_inspect_agent` / `inspect` | Bounded event stream, incremental cursors, input receipts, and notification diagnostics |
| Interrupt & close | `pi_interrupt_agent` / CLI `close` | Cooperative soft interrupt preserves runtime when possible; `close` verifies process-group/Job cleanup |
| Parent Q&A | `ask_parent` → `pi_answer_agent` | Child pauses for explicit parent decisions on permissions or material design choices |
| Model discovery | CLI `models` | Reads `enabledModels` and default model/thinking settings from Pi's `settings.json` without starting the daemon |
| Idempotency & recovery | `request_id` + SQLite WAL | Safe replay on identical retries; supports disconnect recovery, auto-wake, and `respawn` |

## Boundaries

- **Not an OS sandbox**: Managed Pi runs with your OS user permissions and does not inherit Codex's sandbox. `access=read` narrows managed built-in tools (`read/grep/find/ls`) and inherited MCP to read-only exposure, without restricting user-installed Pi extensions.
- **Separate from host native subagents**: Runs outside Codex `/agents` and AGY `invoke_subagent` / `swarm`.
- **Writer exclusivity**: At most one managed writer per directory or nested subtree (use separate git worktrees for parallel writers). Does not lock files against your editor or parent agent.
- **No hidden side effects**: No hooks, no automatic shell retries, no implicit model fallbacks, and no automatic worktree creation or merging.

## Testing

```bash
python3 -m pip install -r tests/requirements.txt
python3 scripts/validate_package.py
python3 -m unittest discover -s tests -v
```

- Run isolated offline Pi SDK lifecycle tests: `SUBAGENT_PI_LIVE_PI=1 python3 -m unittest discover -s tests -v`
- Run live model smoke test (**incurs model usage**): `python3 scripts/live_smoke.py --allow-model-call`

## Documentation

| Document | Contents |
| --- | --- |
| [docs/getting-started.md](docs/getting-started.md) | Codex / AGY / Windows installation, first run, upgrades, and removal |
| [docs/lifecycle.md](docs/lifecycle.md) | Identities, state machines, worktrees, messaging, interrupts, and wait semantics |
| [docs/configuration.md](docs/configuration.md) | `config.toml`, profiles, model/thinking settings, and timeouts |
| [docs/inheritance.md](docs/inheritance.md) | Codex & AGY skills / MCP inheritance rules and security boundaries |
| [docs/cli.md](docs/cli.md) | CLI commands and flags reference |
| [docs/recovery.md](docs/recovery.md) | Disconnects, idempotent retries, daemon crashes, and lock recovery |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common issues and `doctor` diagnostics |
| [docs/architecture.md](docs/architecture.md) | Module boundaries, data model, and platform mechanics |
| [docs/testing.md](docs/testing.md) | Offline suite, SDK integration tests, and CI matrix |
| [docs/sources.md](docs/sources.md) | Protocol specifications and design references |
