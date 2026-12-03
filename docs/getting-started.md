# Getting started

## 环境

- **系统**：Linux / WSL2 或 Windows 原生（不支持 macOS）。状态目录需放在本地文件系统（WSL 用 Linux 文件系统，Windows 用 NTFS），不要放在网络文件系统上。
- **依赖**：Python 3.11+、Node.js 22.19+、已配置好模型认证的官方 Pi ≥1.7.0，以及 Codex CLI 或 Antigravity (AGY)。

```bash
python3 --version
node --version
pi --version
```

插件通过所选 Pi 可执行文件定位其公开 SDK 并启动受管子进程，不修改 Pi 或宿主安装文件。

## 本地插件安装

在源码目录执行（以 Codex 为例）：

```bash
python3 scripts/install.py --pi "$(command -v pi)" --register
export PATH="$HOME/.local/bin:$PATH"
```

默认路径：

- Codex 插件目录：`~/.local/share/subagent-pi-marketplace/plugins/subagent-pi`
- 本地 marketplace 清单：`~/.local/share/subagent-pi-marketplace/.agents/plugins/marketplace.json`
- CLI 链接：`~/.local/bin/subagent-pi`
- 状态目录：`~/.subagent-pi`（Windows 为 `~/.local/state/subagent-pi`）

`--register` 仅执行 `codex plugin marketplace add`。随后在 Codex 中打开 `/plugins`，从 **Subagent Pi Local** 安装 **Subagent Pi**（或运行 `codex plugin add subagent-pi@subagent-pi-local`），再开启新会话。

Codex 安装使用原生 `.codex-plugin/plugin.json` / `.mcp.json`，固定 Python 解释器与状态目录、透传 `CODEX_HOME`、`XDG_RUNTIME_DIR` 与标准代理环境变量，并配置 `tool_timeout_sec = 3630` 以覆盖 1 小时等待。

## Antigravity (AGY) 安装

AGY 默认与 Codex 和 CLI 共用同一状态目录（Linux 为 `~/.subagent-pi`），按 scope 各自隔离宿主来源。

**方式 1：使用安装脚本（推荐，固定解释器路径并安装 CLI）**

```bash
# 仅安装 AGY（默认安装到 ~/.gemini/config/plugins/subagent-pi）
python3 scripts/install.py --target agy --pi "$(command -v pi)"

# 同时安装 Codex 和 AGY
python3 scripts/install.py --target both --pi "$(command -v pi)" --register
```

若本机已安装其中一个宿主，追加安装另一个宿主时会自动保留已有的兼容 CLI 链接。

**方式 2：直接通过 AGY CLI 安装源码目录**

```bash
agy plugin validate .
agy plugin install .
```

仓库内置的 `mcp_config.json` 通过跨平台 `scripts/mcp-launcher.mjs` 自动定位 Python 3.11+（Windows 下自动设置 `PYTHONUTF8=1`）。

AGY 下的使用要点：

- **服务名与权限**：MCP server 键为 `pi`，在 AGY 中自动命名空间为 `subagent-pi_pi`。如需免逐次弹窗批准，可在 AGY 权限配置放行 `mcp(subagent-pi_pi/*)`。
- **Lazy loading 与双等待工具**：默认保持 AGY lazy loading，已配置 `timeoutSeconds: 3630`。除 9 个通用工具外，AGY 额外提供 `pi_wait_agent_background`（`background: "always"` 走 AGY 原生后台异步唤醒）；同步阻塞或 `timeout_seconds=0` 即刻检查仍用 `pi_wait_agent`。
- **显式传 `scope`**：AGY Language Server 会在多个并发会话间共享同一个 MCP 进程，因此 AGY 模式禁用隐式默认 `scope` 复用。首次 `pi_spawn_agent(cwd=...)` 会返回新 `scope` ID（丢包重试同 `request_id` 具备幂等性），后续调用需显式传入该 `scope`。

## Windows 原生安装

在原生 PowerShell 中确认 `python`、`node`、`pi.cmd` 可用后执行：

```powershell
python scripts/install.py --pi (Get-Command pi.cmd).Source --register
# 或安装 AGY / 双宿主：
python scripts/install.py --target both --pi (Get-Command pi.cmd).Source --register

$env:Path = "$HOME\.local\bin;$env:Path"
subagent-pi.cmd doctor
```

Windows 注意事项：

- Pi 需通过官方 npm 安装（需包含公开 SDK）。Pi 的 Bash 工具依赖 Git for Windows；若 Git 不在默认目录，按 Pi 文档在 `settings.json` 配置 `shellPath` 或启用 PowerShell 工具。
- CLI 会生成 `subagent-pi.ps1` 与 `subagent-pi.cmd`（无需符号链接权限），支持中文和空格路径。在 PowerShell 5 中传复杂 JSON 参数时优先使用 `subagent-pi.ps1` 或 `call --json -`。
- daemon 使用私有 Named Pipe，worker 使用独立 Job Object 追踪和清理后代。Windows 与 WSL 的路径、运行时和状态目录彼此独立，不要混用。

## 首次使用与 scope

首次调用 `pi_spawn_agent` 时传入实际工作区的绝对路径：

```json
{
  "cwd": "/absolute/path/to/repository",
  "name": "cache-review",
  "access": "read",
  "task": "检查缓存失效逻辑，只报告问题，不修改文件。",
  "request_id": "cache-review-1"
}
```

保存返回的 `scope`、`agent_id`、`run_id`：

- **Codex**：首次带 `cwd` 的 spawn 会为当前连接绑定默认 scope，后续调用可省略 `scope`；显式传入其他 `scope` 只影响当次调用，不覆盖连接默认值。也可用可选启动器提前绑定：

```bash
subagent-pi codex -C /absolute/path/to/repository
```

  启动器识别位于 `--` 之前的 `-C` / `--cd` 目录参数并把其余参数原样交给 Codex。
- **AGY**：每次后续调用都显式传入返回的 `scope`（除非通过 `PI_AGENTS_SCOPE` 固定了单会话作用域）。
- **CLI**：`subagent-pi spawn --cwd DIR --task TEXT` 省略 `--scope` 时自动建新 scope；其他 CLI 命令需传 `--scope ID` 或设置 `PI_AGENTS_SCOPE`。

## 工作目录不同与恢复

子代理始终读取 **scope 目录** 下的 `SUBAGENT-PI.md`，不读取子工作目录或祖先目录的 `AGENTS.md`/`CLAUDE.md`。并发 writer 使用独立 git worktree 时，应先为原仓库打开 scope，再将 worktree 路径作为子代理 `cwd`，详见 [Scope 与 worktree](lifecycle.md#scope-与-worktree)。

查找已有 scope 与任务：

```bash
subagent-pi scope list
subagent-pi list --scope SCOPE_ID
```

Codex 会话恢复可用 `PI_AGENTS_SCOPE=SCOPE_ID subagent-pi codex resume`。更多恢复流程见 [recovery.md](recovery.md)。

## 不支持插件的 Codex 版本

仅在宿主不支持插件机制时使用手动回退，避免与插件模式重复注册：

```bash
codex mcp add subagent-pi -- python3 "$HOME/.local/share/subagent-pi-marketplace/plugins/subagent-pi/bin/subagent-pi" mcp
mkdir -p "$HOME/.agents/skills"
ln -s "$HOME/.local/share/subagent-pi-marketplace/plugins/subagent-pi/skills/subagent-pi" "$HOME/.agents/skills/subagent-pi"
```

## 升级与移除

升级前先收尾驻留任务并停止 daemon，再重新安装：

```bash
subagent-pi close AGENT_ID --scope SCOPE_ID
subagent-pi daemon stop
python3 scripts/install.py --target both --force   # 按实际宿主选 codex / agy / both
```

- **Codex**：升级文件后需在 `/plugins` 重新安装插件（或执行 `codex plugin remove subagent-pi@subagent-pi-local && codex plugin add subagent-pi@subagent-pi-local`），再开启新会话。
- **AGY**：安装后在 AGY 设置的 **MCP Servers** 中刷新 `subagent-pi_pi`（或开启新会话）。

升级会保留状态目录并自动按迁移表升级 SQLite 账本（当前 schema v8 / IPC v4）；旧版程序不会打开升级后的数据库。移除时先停止 daemon，卸载宿主插件并删除安装目录及 CLI 链接；状态目录按需手动清理。
