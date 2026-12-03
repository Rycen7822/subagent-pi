# Configuration

## 配置文件

默认路径：Linux 下为 `~/.subagent-pi/config.toml`（Windows 下为 `~/.local/state/subagent-pi/config.toml`，均可通过 `PI_AGENTS_HOME` 调整）。完整样例见 `examples/config.toml`。

daemon 启动时加载配置；修改后先收尾并关闭驻留 agent 再重启 daemon。已有 agent 保留各自创建时的启动参数，但每次重新 boot 会重读 `profile.env` 和宿主继承文件。

```toml
pi_command = ["/home/you/.local/bin/pi"]
max_resident_agents = 4
max_agents_per_scope = 16
rpc_timeout_seconds = 20
startup_timeout_seconds = 30
default_idle_timeout_seconds = 1800
resident_idle_timeout_seconds = 300
daemon_idle_timeout_seconds = 300
max_wait_seconds = 3600
event_max_count_per_agent = 20000
```

关键字段说明：

- `pi_command`：argv 数组（不经过 shell），指向官方 Pi ≥1.7.0 可执行文件。安装器 `--pi` 只在 `config.toml` 不存在时写入，不覆盖已有配置。
- `node_executable`（可选）：显式指定运行受管 Pi SDK 子进程的 Node.js ≥22.19 可执行文件路径（也可由环境变量 `PI_AGENTS_NODE` 提供；安装器默认把安装时的 `node` 写入 MCP `env`）。
- `max_resident_agents`：同时驻留的子进程上限。满额时自动卸载最久未活动的已结算空闲 agent（保留会话）；无可卸载对象才返回 `capacity_exceeded`。
- `resident_idle_timeout_seconds`：已结算空闲子进程的自动卸载时间（默认 5 分钟）。读取和遥测不续期，空闲消息会续期。
- `daemon_idle_timeout_seconds`：所有子代理停止工作且无待处理等待/通知后，daemon 自动退出的等待时间（默认 5 分钟）；关闭最后一个驻留子代理后会立即自动退出，下次调用按需重新拉起。

## 宿主继承（Codex / Antigravity）

```toml
[inheritance]
enabled = true       # 总开关
skills = true        # 继承宿主 skills 与工作区 .agents/skills
mcp = true           # 继承宿主 MCP servers
host_source = "auto" # auto（随调用宿主分流）| codex | agy
mcp_protocol_mode = "auto"
child_env = []       # 显式授权传递给子进程的环境变量名（仅写名称）
# codex_home = "/abs/path"
# agy_home = "/abs/path"
```

- 宿主类型（`codex` / `agy`）与源目录在打开 scope 时确定并持久化；显式配置的目录或环境变量指向不存在的路径会直接报错。
- 即使默认的全局宿主目录不存在，工作区 `.agents/skills`（以及 AGY 下的 `.agents/skills.json` / `.agents/plugins.json`）仍会被收集。
- 环境变量值只保存在 daemon 内存中（重启后需所属客户端重新打开 scope 绑定）；基础运行键与不含 `@` 凭据的标准代理变量（`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY` 及小写）会默认透传并随 scope 持久化，含 `@` 凭据的代理仅驻留内存不落盘。用 `subagent-pi doctor --inheritance` 查看诊断（只输出名称和来源，不打印值）。详细规则见 [inheritance.md](inheritance.md)。

## Profiles

```toml
[profiles.default]
ambient_extensions = true   # false 可关闭 Pi 自身 extensions 加载
ambient_skills = true       # false 可关闭 Pi 自身 skills 加载
extensions = []
skills = []
tools = ["read", "bash", "edit", "write", "grep", "find", "ls"]
# model = "provider/model-id"
# provider = "provider"
# thinking = "medium"
```

- **模型与推理深度**：优先级为 `spawn` 参数 > `profile` 配置 > Pi 默认设置。`thinking` 会按所选模型实际支持的等级校验，不支持时直接报错并列出可选项。
- **上下文文件**：受管子代理始终加载 Pi 全局 `AGENTS.md`（按 Pi 默认优先级）以及 scope 目录下的 `SUBAGENT-PI.md`，不加载子工作目录或其祖先的 `AGENTS.md`/`CLAUDE.md`。
- **Pi 配置目录**：默认沿用打开 scope 的客户端的 `PI_CODING_AGENT_DIR`（未设置即 `$HOME/.pi/agent`），可在 `[profiles.<name>.env]` 中覆盖。
- **Builtin 工具限制**：`tools` 仅控制 Pi 内建工具，由 `extensions/managed-surface.ts` 按 `sourceInfo.path = "<builtin:NAME>"` 精确启停并回读验证，不会误伤扩展注册的同名工具。`access=read` 会将内建工具收窄为 `read/grep/find/ls` 并限制继承 MCP 仅暴露只读工具，但这不是 OS 沙箱；如需隔离用户扩展，将 `ambient_extensions` 设为 `false`。
- **自定义 provider / 环境**：可在 `[profiles.<name>]` 中指定 `extensions = [...]` 与 `[profiles.<name>.env]` 字符串环境变量（每次启动重读，值不落盘到 launch snapshot）。

## 超时模型

| 配置项 | 作用 | 默认值 |
| --- | --- | --- |
| `startup_timeout_seconds` | Pi 子进程握手与 bridge 就绪超时 | `30s` |
| `rpc_timeout_seconds` | 单次控制 RPC 与 UI 回复写入超时 | `20s` |
| `default_idle_timeout_seconds` | 模型连续无进展（静默）超时；工具执行与父代理问答期间暂停计时 | `1800s` |
| `wait` `timeout_seconds` | 单次等待调用上限，不停止后台任务 | `600s`（上限 `3600s`） |

任务没有总运行时限，仅受模型静默阈值约束。标准安装已在 Codex `.mcp.json`（`tool_timeout_sec = 3630`）和 AGY `mcp_config.json`（`timeoutSeconds = 3630`）中覆盖最长等待。

客户端 IPC 预算按操作类型推导：`wait` 为 `max(45s, timeout_seconds + 10s)`，启动/回收类写操作按 `2 * startup_timeout_seconds + rpc_timeout_seconds + 10s` 计算，其他查询为 `45s`。

## 资源与数据保留

- **有界内存与输出**：单条 Pi JSONL 帧上限 `8 MiB`；每个 agent 保留最近约 `20,000` 条规范化事件；单次结果快照上限 `1 MiB`（超长标记 `result_truncated=true`）；子进程 stderr 日志上限 `512 KiB`。
- **无自动 GC**：磁盘上的结果文件、Pi session 和请求账本默认长期保留，避免丢失未复核证据；长期使用后可按需手动归档已结束的 scope 数据。
