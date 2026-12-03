# Subagent Pi

[English](README.md) | **简体中文**

![Subagent Pi](assets/subagent-pi.gif)

把本地 [Pi](https://github.com/earendil-works/pi) coding agent 接入 **Codex** 和 **Antigravity (AGY)** 的持久化子代理插件。

**MCP + 极薄 Skill + CLI + 按需启停本地 daemon。无 hooks，不修改 Pi 或宿主安装。**

## 特性概览

- **双宿主原生支持**：同一套 Runtime 与 CLI 同时支持 Codex（9 个日常工具，`codex queue` 异步唤醒）和 Antigravity（10 个日常工具，含原生后台等待 `pi_wait_agent_background`）。
- **完整生命周期控制**：异步启动、任务内 steering、后续任务、有界轨迹检查、合作式软中断、空闲自动卸载与按需 daemon 自动退出（关闭最后子代理后或停止工作 5 分钟后自动停掉）与会话恢复。
- **按宿主自动继承**：在保留 Pi 自身配置的前提下，Codex 继承 `~/.codex`（桥接工具 `codex_mcp`），AGY 继承 `~/.gemini/config` 及已启用全局用户插件（桥接工具 `agy_mcp`）。
- **独立上下文边界**：受管子代理只读 Pi 全局 `AGENTS.md` 和 scope 目录的 `SUBAGENT-PI.md`，不混入子目录的 `AGENTS.md`/`CLAUDE.md`。
- **零构建依赖**：基于 Python 3.11+ 标准库、Node.js 22.19+ 和原版 Pi ≥1.7.0 公开 SDK，支持 **Linux / WSL2 / Windows 原生**（暂不支持 macOS）。

## 快速安装

先确认本机已有 Python 3.11+、Node.js 22.19+ 和 Pi ≥1.7.0（以及对应宿主 Codex 或 Antigravity）。

### Codex（Linux / WSL2）

```bash
python3 scripts/install.py --pi "$(command -v pi)" --register
export PATH="$HOME/.local/bin:$PATH"
subagent-pi doctor
```

然后在 Codex 中打开 `/plugins`，从 **Subagent Pi Local** 安装 **Subagent Pi** 并开启新会话。

### Codex（Windows PowerShell）

```powershell
python scripts/install.py --pi (Get-Command pi.cmd).Source --register
$env:Path = "$HOME\.local\bin;$env:Path"
subagent-pi.cmd doctor
```

详细说明见 [Windows 原生安装](docs/getting-started.md#windows-原生安装)。

### Antigravity (AGY)

```bash
# 方式 1：安装到 ~/.gemini/config/plugins/subagent-pi 并同步安装 CLI（可传 --target both 同时装双宿主）
python3 scripts/install.py --target agy --pi "$(command -v pi)"
export PATH="$HOME/.local/bin:$PATH"
subagent-pi doctor

# 方式 2：直接从源码目录安装（Linux / WSL2 / Windows 通用）
agy plugin validate .
agy plugin install .
```

AGY 侧 MCP 服务名为 `subagent-pi_pi`（默认 lazy loading，`timeoutSeconds: 3630`）。如需免逐次确认，可在 AGY 权限规则放行 `mcp(subagent-pi_pi/*)`。

## 使用示例

在 Codex 或 AGY 中直接委托：

> 使用 Subagent Pi，在当前项目创建一个只读子代理检查缓存失效逻辑。你继续其他工作，完成后回收结果再做总结。

或直接通过 CLI 操作（与 MCP 共用同一个 daemon 和 SQLite 账本）：

```bash
# 查看 Pi settings.json 中配置的 enabledModels
subagent-pi models

# 打开 scope 并启动子代理，保存返回的 scope / agent_id / run_id
subagent-pi spawn --cwd /absolute/path/to/project --access read --name cache-review \
  --task '检查缓存失效逻辑，只报告问题，不修改文件' --request-id cache-review-1

# 查看轨迹 / 任务内发消息 / 等待结果
subagent-pi inspect AGENT_ID --scope SCOPE_ID
subagent-pi send-message AGENT_ID --scope SCOPE_ID --message '优先检查索引刷新路径' --request-id cache-priority-1
subagent-pi wait RUN_ID --scope SCOPE_ID --timeout-seconds 3600

# 按名称读结果或检索历史
subagent-pi result --agent cache-review --scope SCOPE_ID
subagent-pi list --scope SCOPE_ID --query cache --limit 10
```

在 Codex 终端中，也可用可选启动器 `subagent-pi codex`（支持 `-C /path`）提前为当前项目绑定 scope。

## 能力一览

| 能力 | 接口 | 说明 |
| --- | --- | --- |
| 异步启动 | `pi_spawn_agent` / `spawn` | 显式传入绝对 `cwd`，默认写入权限，可切 `access=read` |
| 任务内消息 | `pi_send_message` / `send-message` | 活动时走原生 steering；空闲时仅写入历史，不启动模型 |
| 后续工作 | `pi_followup_task` / `followup-task` | 活动时加入当前 run；空闲时起新 run，自动唤醒已卸载会话 |
| 等待结果 | `pi_wait_agent` / `pi_wait_agent_background` | `any` 逐批返回，`all` 等整组终态；AGY 额外提供后台异步等待 |
| 轨迹检查 | `pi_inspect_agent` / `inspect` | 有界事件流、增量 cursor、控制回执与通知诊断 |
| 中断与卸载 | `pi_interrupt_agent` / CLI `close` | 软中断优先保留进程；`close` 终止并核验进程组/Job |
| 提问与回答 | `ask_parent` → `pi_answer_agent` | 子代理遇到权限或设计抉择时暂停等待父代理明确回复 |
| 模型列表 | CLI `models` | 不启动 daemon，直接读取 Pi `settings.json` 中的 `enabledModels` 与默认模型 |
| 幂等与恢复 | `request_id` + SQLite WAL | 同 key 同参数安全回放；支持断线重连、自动唤醒与 `respawn` |

## 边界说明

- **不是 OS 沙箱**：Pi 子进程以当前 OS 用户权限运行，不继承 Codex 沙箱。`access=read` 仅收窄受管 builtin（`read/grep/find/ls`）与继承 MCP 的只读暴露面，不限制用户自行安装的 Pi 扩展。
- **不进入宿主原生子代理界面**：独立于 Codex `/agents` 与 AGY `invoke_subagent` / `swarm`。
- **并发写互斥**：同一或嵌套目录只允许一个受管 writer（并发写请用独立 git worktree），但无法阻止编辑器或主代理同时修改文件。
- **无隐式副作用**：不安装 hooks，不自动重试已执行的 shell，不自动回退模型，不自动创建/合并 worktree。

## 测试与验证

```bash
python3 -m pip install -r tests/requirements.txt
python3 scripts/validate_package.py
python3 -m unittest discover -s tests -v
```

- 启用隔离 Pi SDK 离线测试：`SUBAGENT_PI_LIVE_PI=1 python3 -m unittest discover -s tests -v`
- 本机真实模型冒烟测试（**会消耗模型额度**）：`python3 scripts/live_smoke.py --allow-model-call`

## 文档导航

| 文档 | 内容 |
| --- | --- |
| [docs/getting-started.md](docs/getting-started.md) | Codex / AGY / Windows 安装、首次使用与升级移除 |
| [docs/lifecycle.md](docs/lifecycle.md) | 身份、状态机、worktree、消息、中断与等待语义 |
| [docs/configuration.md](docs/configuration.md) | `config.toml`、profiles、模型/推理与超时配置 |
| [docs/inheritance.md](docs/inheritance.md) | Codex 与 AGY 的 skills / MCP 继承规则与安全边界 |
| [docs/cli.md](docs/cli.md) | CLI 命令与参数速查 |
| [docs/recovery.md](docs/recovery.md) | 断线、幂等重试、daemon 崩溃与锁恢复 |
| [docs/troubleshooting.md](docs/troubleshooting.md) | 常见故障排查与 `doctor` 诊断 |
| [docs/architecture.md](docs/architecture.md) | 模块边界、数据模型与平台实现 |
| [docs/testing.md](docs/testing.md) | 离线套件、SDK 集成测试与 CI 矩阵 |
| [docs/sources.md](docs/sources.md) | 协议规范与设计参考 |
