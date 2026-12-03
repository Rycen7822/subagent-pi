# Recovery

## MCP 断线与重连

MCP adapter 只是无状态客户端；连接断开、宿主退出或取消等待均不会终止 daemon 或 Pi。

重新排查与接管：

```bash
subagent-pi scope list
subagent-pi list --scope SCOPE_ID
subagent-pi inspect AGENT_ID --scope SCOPE_ID --detail full
```

- 新建的 MCP 连接需显式传入原 `scope` ID（相同 `cwd` 不会自动复用旧 scope）。读取历史结果不要求恢复 Pi 进程。
- 若 daemon 重启后丢失内存中的环境凭据快照，由所属客户端调用 `pi_context` 或执行 `subagent-pi scope open --cwd ORIGINAL_WORKSPACE --scope SCOPE_ID` 重新绑定；仅在 `spawn` 中传旧 scope 不会重新采集环境。

## 空闲卸载后继续工作

已核验卸载的 agent（`dormant`/`closed` 且 `cleanup=verified`）保留会话和结果，可直接发后续任务自动唤醒，无需先 `respawn`：

```bash
subagent-pi followup-task AGENT_ID --scope SCOPE_ID \
  --message '继续检查索引刷新路径；先核实已完成的工作。' --request-id continue-index-1
```

`pi_followup_task` 会以原模型/推理配置启动新 run；`pi_send_message` 在空闲时只写入历史，不启动模型。

## 幂等与不确定状态

- 写操作在 `(scope, request_id)` 内记录操作名与参数摘要：同 key 同参数重试返回历史回执（`replayed=true`），同 key 改参数报 `idempotency_conflict`。
- AGY 共享模式下首次无 `scope` 的 `pi_spawn_agent` 会基于 `(cwd, request_id)` 派生持久 scope，丢包或重启 adapter 后重试仍可命中原回执。
- 若 daemon 在执行中途崩溃，账本仅存 `pending` 而无回执，重试会返回 `request_uncertain`。此时不要盲目更换参数重发，先检查 `inspect`、结果文件、Pi session 与工作区 diff 再决定下一步。
- CLI 省略 `--request-id` 时会自动生成并返回 ID；需要跨进程可靠重试的脚本应从首次调用起显式指定固定 ID。

## Daemon 崩溃与孤儿进程

新 daemon 无法重新接管旧进程的匿名 stdio。启动对账时会核验 `owner.json`、进程身份（Linux boot ID + 启动 tick，或 Windows 进程创建时间 + Job 归属）：

- 崩溃前仍在执行的 run 标为 `crashed`，排队中的 run 标为 `cancelled`。
- `owner.json` 缺失、guard 被强杀或后代清理无法证明时，agent 标为 `orphaned`（`cleanup=unknown`）并禁止自动恢复。
- 确认并清理旧实例后再显式恢复：

```bash
subagent-pi close AGENT_ID --scope SCOPE_ID --request-id cleanup-old-instance
subagent-pi respawn AGENT_ID --scope SCOPE_ID --message '先检查已有改动与测试状态，不重复执行不确定的操作'
```

## Session 锁与人工介入

每个受管 agent 拥有独立的私有 session 目录，guard 通过文件锁保证同一 agent 只有一个受管 writer（不限制用户绕过插件直接用普通 `pi` 打开同一目录）。

若 guard 在写入完整 `owner.json` 前异常退出，或遇到 `ownership_unknown`（权限不足、元数据损坏、无法核验残留进程组），请先人工确认旧进程组/Job 已彻底退出，再处理旧状态或新建独立 agent 接续。

## Respawn 的边界

`respawn` 保留逻辑 `agent_id`、启动配置和 Pi session，并递增 `generation`。它不会恢复中断的 shell 进程、修复损坏的 Pi session、保留服务端 KV cache 或自动重放已中断任务。

## 通知交接失败与 `--peek`

当 Codex 父通知处于 `unknown` 或 `recall_failed` 时，普通 `wait`/`result` 会在交接完成前拒绝消费。此时可用 `--peek` 只读已保存的结果正文（不消费关注、不撤回也不重发通知）：

```bash
subagent-pi result RUN_ID --scope SCOPE_ID --peek
```

配合 `subagent-pi inspect AGENT_ID --scope SCOPE_ID --detail full` 排查通知错误；分页翻页时继续携带 `--peek` 和返回的 `run.id` / `next_offset`。

Windows 上，daemon 确认 `shutdown` 请求或关闭 Named Pipe 后，进程与 SQLite/锁句柄可能仍在收尾；升级或删除状态目录前应确认 daemon 进程已完全退出。
