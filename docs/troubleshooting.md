# Troubleshooting

## Doctor

```bash
subagent-pi doctor
subagent-pi daemon status
subagent-pi scope list
```

doctor 不调用模型，只检查本地程序路径、配置和运行时信息。它不验证 provider 登录有效性或当前模型额度，也不伪报 Codex plugin load 成功。

## Pi not found

安装时使用 `--pi "$(command -v pi)"`，或在状态目录 config.toml 设置 pi_command。对于 nvm/npm 多版本环境，daemon 的 PATH 可能来自启动它的宿主，与当前终端不同。优先使用绝对路径。

改变 PI_AGENTS_PI 或配置后要重启 daemon；已经启动的 daemon 不会观察新终端环境变化。

## 自定义模型不可用

受管子代理默认加载 Pi 自身的 ambient extensions（可用 profile 的 `ambient_extensions = false` 显式关闭）。如果 provider 由某个扩展注册，先确认该扩展在普通 `pi` 里可用，再在 profile 里加 `extensions = [...]`；无关插件太多时可以按 profile 关掉 ambient extensions。认证、代理、模型支持仍由 Pi 负责。

## builtin 工具面没有生效

只有限制 builtin 的 profile（例如 `reader`）才需要 `extensions/managed-surface.ts`，并且必须验证后才算生效：

- `invalid_config: Restricting built-in tools requires .../extensions/managed-surface.ts`：安装里缺少该扩展，请恢复它或让 profile 允许全部 builtin。
- `tool_surface_unavailable`：子 Pi 从未报告工具面（扩展没加载或没运行）。看 `agents/AGENT_ID/stderr.log` 里有没有 `subagent-pi-surface applied ...`。
- `tool_surface_unapplied`：扩展报告的结果与 profile 不一致（行内含 `builtins=`/`expected=`）。这通常意味着 Pi 版本变化使工具来源标记改变，或另一个扩展在同一会话里改动了激活集合。

这两种错误都会让本次 spawn 失败（不会启动一个未经确认的受管子代理）；子进程已按正常失败路径清理。用 `--tools`/`--exclude-tools` 按名字过滤会误伤扩展注册的同名工具，因此本插件不使用它们。

因此，限制 builtin 的 profile 需要 `pi_command` 指向真正能加载扩展的 Pi：把 `pi_command` 指向一个不加载扩展的替身/包装器时，受管子代理会以 `tool_surface_unavailable` 失败。不使用限制时（允许全部 builtin + `access=write`）不需要该扩展，也不会被验证。

## 子代理用了错误的 Pi 配置目录

子 Pi 使用**打开 scope 的客户端**的 `PI_CODING_AGENT_DIR`（与 `HOME` 同类的非秘密路径），经 scope 快照传到 daemon 与 worker；daemon 重启后按 scope 记录恢复，未设置时用 Pi 默认的 `$HOME/.pi/agent`。因此：确认启动 CLI/MCP 的那个进程里该变量指向预期的目录；如果希望固定为某个目录，可在 profile 里显式设置 `[profiles.x.env] PI_CODING_AGENT_DIR = "..."`（优先于环境）。它只影响 Pi 的配置目录定位，不复制任何凭据。

## 启动失败或没有响应

检查状态目录的 daemon.log 及 agents/AGENT_ID/stderr.log。受管 SDK 把普通 stdout 写入（含 console）重定向到 stderr，JSONL stdout 留给协议；直接写原始文件描述符绕过此通道仍可能产生 protocol_warning。超过 8 MiB 的一条事件会导致停止。

初始启动等待与正常控制 RPC 分开配置。出现 rpc_timeout 时，不能推断任务没有执行；查询账本并使用相同 request_id。磁盘很忙或首次启动 Pi 很慢时适度增加 startup_timeout_seconds。

Pi 的项目 trust、环境初始化或扩展装载行为可能影响 RPC 启动。本插件不绕过它们；先在同目录确认 Pi 自己能正常运行。

## Codex 看不到工具

插件安装后开始新会话；确认没有同时通过全局 MCP 又注册同一个服务。使用 `/mcp` 检查连接，并实际尝试带 cwd 的 pi_spawn_agent。deferred/tool-search 能否发现属于 Codex 版本和 provider 行为，不是本插件保证。

0.8.0 在 Codex 日常发现列表包含 9 个工具（含 `pi_send_message`、`pi_followup_task`、`pi_interrupt_agent`），在 AGY 包含 10 个工具（额外提供后台等待工具 `pi_wait_agent_background`）；`pi_context`、`pi_send_input`、`pi_close_agent`、`pi_respawn_agent` 留在显式管理面（AGY 下通过 CLI 执行）。仅找不到这些管理工具不等于服务故障。如果 skill 仍要求先 pi_context、使用 pi_send_input，要求 pi_ack_result，或常规停止用 pi_close_agent，检查是否载入旧版本。

在 AGY 中，如果长等待在 3 分钟（180s）被宿主中断，检查安装的 `mcp_config.json` 是否包含 `"timeoutSeconds": 3630` 并刷新 `subagent-pi_pi` MCP 服务；如果多会话调用报缺少 `scope`，确保在首次 `pi_spawn_agent(cwd=...)` 后把返回的 `scope` 显式传给后续工具调用。

`subagent-pi --version`、`subagent-pi schemas` 只反映 PATH 对应 CLI。源码更新、git push 和重新复制 marketplace 文件不会刷新当前会话；需按 [升级步骤](getting-started.md#升级与移除) 同步安装代码、Codex 缓存、skill/docs，再开启新会话。不单独覆盖缓存中的 SKILL.md，以免新指引配旧 schema。

安装后的 MCP 配置是绝对路径。如果移动或删除安装源目录，Codex 缓存中的配置可能仍指向旧位置，需要重新安装。CLI 被移除不一定影响已经使用绝对 Python 路径的 MCP，但不能依赖残留环境。

## wait 经常立即返回

省略选择时，已完成但未成功交付的 run 会立即就绪；用原父会话的 wait / result 成功读取后，默认等待会排除它们。list / inspect 或其他父会话读取不会消费关注。显式 run_ids 故意允许重读；继续协调时改传剩余 run_ids，或省略选择。若输出失败或通知交接失败，先查看 parent_notifications；需要查看正文时用 CLI result --peek，只读且保留未决关注。自定义 CODEX_HOME 时检查新安装的原生清单是否透传该变量；更新清单不会重绑定旧 scope。

只有进度而没有终态时，wait 不应提前返回。需要输入的 Pi 请求会返回 needs_input，使用 pi_answer_agent 明确回答，不自动批准。

## writer conflict

同一/嵌套 cwd 的另一个受管理 writer 可能仍在活动，或清理状态未核验。已结算、无待答问题的冲突 writer 可在新 writer 准入时自动卸载；仍报冲突时先查看其状态。继续同一 agent 的工作可用 followup-task；并发写入使用独立 worktree，并显式保留原 workspace scope，见 [lifecycle.md](lifecycle.md#scope-与-worktree)。只读审查选 access=read；仅改 name 不能改变目录冲突，父代理也应避免编辑子代理负责的文件。

## Permission denied / sandbox

Unix socket / Windows Named Pipe 与数据目录属于同一 OS 用户。Codex 宿主若阻止访问 socket 或启动进程，需要按宿主批准策略处理。不要自动关闭沙箱或使用提权参数。本插件不会复制 Codex 权限到 Pi，部署者应明确选择能接受的外部 worker 权限边界。

## 实际模型 smoke test

`scripts/live_smoke.py --allow-model-call` 会建立临时测试目录，启动一次 Pi reader 并读一个 marker 文件，可能消耗额度。它不修改真实 repo，也不验证 Codex UI；测试后会关闭 worker。运行失败时查看该测试 scope，而不是无界重试。

Windows 启动失败时先确认使用原生 Python/Node/Pi/Codex，且 Pi npm 安装包含 SDK。使用 `Get-Command pi.cmd` 定位入口。不要把 WSL 路径或 Linux 的 state/socket 路径传给 Windows 运行时。受管进程无法加入 Job、pipe 对端身份不可验证或 Job 归属未知时会明确失败，不会降级为无归属的进程控制。
