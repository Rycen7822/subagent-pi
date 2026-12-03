# CLI reference

CLI 与 MCP 共用同一套 Runtime、schema 和 SQLite 账本。

- **输出约定**：除 `--version` 和 `--help` 外，业务命令 `stdout` 输出单个 JSON 值，诊断写 `stderr`；错误退出码 `2`，用户中断 `130`。`mcp` 子命令 `stdout` 为 JSON-RPC 协议帧。
- **Windows**：PowerShell 中优先用 `subagent-pi.ps1`，cmd.exe 中用 `subagent-pi.cmd`，路径使用 Windows 绝对路径。详见 [Windows 原生安装](getting-started.md#windows-原生安装)。

## 通用命令

```text
subagent-pi [--home DIRECTORY] COMMAND
subagent-pi --version
subagent-pi doctor [--inheritance]
subagent-pi models [--cwd DIR] [--agent-dir DIR]
subagent-pi schemas [--host codex|agy]
subagent-pi call OP --json JSON_OR_DASH
```

- `--home` 位于子命令之前，等价于环境变量 `PI_AGENTS_HOME`。
- `models` 读取 Pi 的全局 `settings.json`（及项目 `.pi/settings.json` 覆盖）并输出 `enabledModels` 与默认模型配置，不启动 daemon。
- `schemas` 打印当前 CLI 对应宿主的日常 MCP 工具定义（`codex` 9 个，`agy` 10 个）。
- `call OP --json -` 从 stdin 读取原始操作 JSON，适合脚本调用。
- 写操作的 `--request-id` 省略时会自动生成并回显；需要可靠重试的脚本应从首次调用起显式固定同一个 key（详见 [recovery.md](recovery.md)）。

## Scope 与启动器

```text
subagent-pi scope open --cwd ABSOLUTE_DIR [--scope EXISTING_SCOPE] [--label TEXT]
  [--host-source auto|codex|agy] [--codex-home DIR] [--agy-home DIR]
subagent-pi scope list
subagent-pi codex [-- CODEX_ARGS...]
```

- CLI `spawn` 省略 `--scope` 时自动按 `--cwd` 打开新 scope；其他业务命令需传 `--scope` 或设置 `PI_AGENTS_SCOPE`。
- `scope open` 不会自动改写已有 MCP 连接的默认 scope；在 MCP 中使用该 scope 需显式传参（或在 Codex 中用 `pi_context` 绑定）。并发 worktree 示例见 [Scope 与 worktree](lifecycle.md#scope-与-worktree)。
- `subagent-pi codex` 解析 `--` 之前的 `-C` / `--cd` 目录并绑定 scope，参数原样透传给 Codex；详见 [首次使用与 scope](getting-started.md#首次使用与-scope)。

## Spawn 与日常交互

```text
subagent-pi spawn [--scope ID] [--cwd DIR] [--name NAME]
  [--profile PROFILE] [--model PROVIDER/MODEL] [--thinking LEVEL] [--access read|write]
  [--idle-timeout-seconds N] [--request-id KEY]
  (--task TEXT | --task-file FILE_OR_DASH)

subagent-pi send-message AGENT_ID_OR_NAME --scope ID
  (--message TEXT | --message-file FILE_OR_DASH) [--request-id KEY]
subagent-pi followup-task AGENT_ID_OR_NAME --scope ID
  (--message TEXT | --message-file FILE_OR_DASH) [--request-id KEY]
subagent-pi answer AGENT_ID_OR_NAME UI_REQUEST_ID --scope ID
  --answer TEXT_OR_TRUE_FALSE [--request-id KEY]
```

- `send-message`：活动时走原生 steering；空闲时仅写入历史，不启动模型。
- `followup-task`：活动时加入当前 run；空闲时创建新 run。两者都会自动加载已核验卸载的会话。
- `answer`：回复 `ask_parent` 或扩展 UI 请求。CLI 会将 `--answer true` / `false` 转为布尔值（用于确认弹窗）；若文本题需要字面字符串 `"true"` / `"false"`，请使用 MCP 或 `call answer --json -`。
- 标识符与正文上限见 [身份与状态](lifecycle.md#身份与状态)，模型与 profile 见 [Profiles](configuration.md#profiles)。

## 观察、等待与结果

```text
subagent-pi list --scope ID [--query TEXT] [--sort updated|created] [--offset N] [--limit N]
subagent-pi inspect AGENT_ID_OR_NAME --scope ID [--after SEQ] [--limit N]
  [--detail tools|full] [--max-bytes N]
subagent-pi wait [RUN_IDS...] --scope ID [--mode any|all] [--timeout-seconds N]
subagent-pi wait --agents NAME_OR_ID... --scope ID [--mode any|all]
subagent-pi result [RUN_ID | --agent NAME_OR_ID] --scope ID [--offset N] [--max-bytes N] [--peek]
```

- `wait`：默认 `--mode any`、上限 `600` 秒（最大 `3600` 秒，`0` 只检查）。`any` 在任一选中任务到达终态或提问时返回；`all` 等待整组选中快照全部终态（提问或超时仍提前返回）。取消等待不停止子代理。
- `result`：按 `RUN_ID` 或 `--agent` 读取终态正文。`wait` 返回的正文已完整时无需再调 `result`；出现 `has_more` 时用返回的 `run.id` 和 `next_offset` 翻页（`--agent` 只取第一页）。`result --peek` 只读正文，不消费通知关注。
- `inspect`：默认返回有界事件与回执；`--detail full` 追加当前/最近任务耗时、用量、结果路径与通知状态（`--max-bytes` 上限 16 KiB）。
- `list`：`--query` 对名称/ID 做大小写不敏感子串过滤，`outstanding` 始终反映整个 scope 的未交付任务。

## 中断、卸载与恢复

```text
subagent-pi interrupt AGENT_ID_OR_NAME --scope ID [--request-id KEY]
subagent-pi close AGENT_ID_OR_NAME --scope ID [--request-id KEY]
subagent-pi respawn AGENT_ID_OR_NAME --scope ID [--message TEXT] [--request-id KEY]
subagent-pi resume AGENT_ID_OR_NAME --scope ID [--message TEXT] [--request-id KEY]
```

- `interrupt`：取消当前受管任务及排队输入并尽量保留进程（映射到 `soft_interrupt`）；无法确认退出时自动升级为核验硬清理。
- `close`：终止并核验进程组/Job，保留会话和结果。
- `respawn`（别名 `resume`）：确保已卸载 agent 重新加载。对存活 worker 返回 `already_running`（若附带 `--message` 会拒绝）。清理状态为 `unknown` 时需先核验旧实例，见 [recovery.md](recovery.md)。

## 兼容输入与显式管理

以下命令对应管理接口 `pi_send_input`，保留旧式调度语义（不在日常 MCP 发现列表中）：

```text
subagent-pi send AGENT_ID_OR_NAME --scope ID
  (--message TEXT | --message-file FILE_OR_DASH) [--interrupt] [--request-id KEY]
subagent-pi steer AGENT_ID_OR_NAME --scope ID
  (--message TEXT | --message-file FILE_OR_DASH) [--request-id KEY]
subagent-pi follow-up AGENT_ID_OR_NAME --scope ID
  (--message TEXT | --message-file FILE_OR_DASH) [--request-id KEY]
```

- `steer`：仅对活动任务生效，等当前 SDK 调用结束后接入同一 run。
- `follow-up`：由 daemon 持久排队为独立新 run。
- `send`：仅用于空闲任务；加 `--interrupt` 会先硬停止并核验旧进程，再以原会话启动新 generation。

## Daemon、MCP 与内置文档

```text
subagent-pi mcp [--host auto|codex|agy]
subagent-pi daemon start | status | stop [--force] | run
subagent-pi guide [TOPIC] [--section SECTION] [--offset N] [--max-bytes N]
```

- 普通 MCP/CLI 会按需拉起 daemon；关闭最后一个子代理或所有子代理停止工作满 5 分钟（`daemon_idle_timeout_seconds`）后 daemon 会自动退出；`daemon run` 用于前台运行或服务托管。
- `daemon stop --force` 会中断当前状态目录下所有 scope 的驻留子代理。
- `guide` 读取当前安装目录内的文档（默认 4 KiB，最大 16 KiB，支持 `--section` 按标题截取）。升级流程见 [升级与移除](getting-started.md#升级与移除)。
