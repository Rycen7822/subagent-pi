# Lifecycle

## 身份与状态

- `scope`：父任务集合与账本分区。
- `agent_id`：长期子代理身份；`name` 为 scope 内唯一可读名称（省略时等同 `agent_id`），操作同时支持 ID 与名称，歧义目标直接拒绝。
- `run_id`：一次委托任务。
- `generation`：受管子进程代际，用于隔离旧实例的迟到事件。
- `request_id`：写操作的幂等键，在 scope 内唯一。

输入限制：

- 名称与 agent 目标：最多 128 字符（允许 Unicode）。
- 技术 ID（`scope`/`run_id`/`request_id`）：最多 128 ASCII 字符，仅允许字母、数字及 `_ . : -`。
- 任务与消息正文：最多 65,536 UTF-8 字节（schema 中标注为 `x-maxBytes`）。

状态集合：

- **Agent**：`starting`、`running`、`needs_input`、`idle`、`stopping`、`dormant`、`closed`、`orphaned`、`crashed`。
- **Run**：`queued`、`starting`、`running`、`needs_input`、`completed`、`failed`、`interrupted`、`crashed`、`cancelled`、`timed_out`。`completed` 表示执行正常结束，不代表结果已通过审核。

## 完成边界

受管 Pi SDK 子进程维护独立的串行任务输入队列，按以下规则界定一次 `run` 的完成：

- 一个 `run` 可以包含多次 SDK prompt、工具调用、重试、自动压缩和扩展续跑；只有队列排空后，子进程才发出携带 `run_id` 的 `managed_task_end`（不以 Pi 的 `agent_end`/`agent_settled` 直接结算）。
- 通过 `AsyncLocalStorage` 保持任务归属：任务结束后的迟到异步输入会被拒绝并记录诊断，不会混入后继任务。
- 队列上限为 256 条 / 8 MiB；专用 JSONL 协议输出通道待写缓冲上限 8 MiB / 256 帧（普通 `stdout` 与 `console` 输出重定向至 stderr）。通道背压超时（45s）或关键帧溢出时子进程以退出码 74 终止，daemon 标记崩溃并取消后续队列。
- 主输入被扩展 `handled` 且未产生 assistant 输出时记为 `failed`，并继续推进排队中的后继任务。
- daemon 在 agent 锁内校验 `generation`、`run_id` 与 `stopping`，终态结算幂等。

## Spawn 与容量

- **Scope 打开与隔离**：
  - **Codex**：首次 `pi_spawn_agent(cwd=绝对路径, ...)` 会打开并绑定连接默认 scope（若由 `subagent-pi codex` 注入了 `PI_AGENTS_SCOPE`，会先用当前 `threadId` 补齐父会话绑定）。
  - **Antigravity (AGY)**：共享无身份 MCP 进程下不复用全局默认 scope；首次无 scope 的 `pi_spawn_agent(cwd=...)` 根据 `(cwd, request_id)` 派生持久 scope（丢包重试具备幂等性），后续调用需显式传入返回的 `scope`。
  - **显式 `scope`**：用于操作已有账本，不替换连接默认值。
- **容量与写互斥**：
  - 默认每 daemon 最多 4 个 resident agent、每 scope 最多 16 个历史 agent。驻留满额时，自动卸载最久未活动的已结算空闲 agent（保留会话）；无可卸载对象才报 `capacity_exceeded`。
  - 同一或嵌套 `cwd` 跨 scope 仅允许一个受管 writer；已结算且无待答问题的冲突 writer 会自动卸载，活跃或未核验的 writer 阻止准入。
  - 空闲 resident 默认 300 秒（5 分钟）后自动卸载（读取与遥测不续期，空闲消息会续期）；当所有子代理停止工作满 `daemon_idle_timeout_seconds`（默认 300 秒）且无活跃等待或待投递通知时，daemon 自动退出，持久会话与结果保留在磁盘上，后续调用按需重新拉起。
  - 显式 `close` 关闭最后一个驻留子代理后（待投递通知结清时），daemon 也会自动退出。

## Scope 与 worktree

`scope` 目录决定 `SUBAGENT-PI.md` 和 AGY 工作区技能来源；子代理 `cwd` 是实际执行目录。并发 writer 使用独立 git worktree 时，先为原仓库打开 scope，再把 worktree 路径传给各子代理的 `cwd`：

```bash
subagent-pi scope open --cwd /absolute/path/to/project
```

随后将返回的 `SCOPE_ID` 显式传给每个 MCP 调用（worktree 需提前创建好）：

```json
{
  "scope": "SCOPE_ID",
  "cwd": "/absolute/path/to/project/.work/worktrees/fix-cache",
  "name": "fix-cache",
  "access": "write",
  "task": "修复缓存失效；只修改相关模块及测试。完成后报告实际 diff 和验证，保留无关改动。",
  "request_id": "fix-cache-1"
}
```

子代理始终读取 scope 目录的 `SUBAGENT-PI.md` 与 Pi 全局上下文，不读取 worktree 或其祖先的 `AGENTS.md`/`CLAUDE.md`。

## 委托上下文

Pi 不会继承父会话的对话历史。发起任务时直接写清必要上下文即可：

```text
目标：修复底栏 Git 增删统计。
已知事实：连续编辑会累计重复计数；入口 src/git-changes.ts。
范围与授权：可修改该模块、相关测试和必要文档；保留无关改动，不提交或推送。
验收：覆盖撤销与部分提交并运行相关测试。
交付：说明根因、改动和验证结果；超出授权范围的决策先提问。
```

复用已有 agent 时，它保留自身 Pi 历史；后续消息只需补充新目标、变化事实与边界。

## 消息、后续任务与中断

| 目的 | MCP / CLI | 行为 |
| --- | --- | --- |
| 任务内消息 / 保存留言 | `pi_send_message` / `send-message` | 活动时走原生 steering；空闲时仅写入历史，不启动模型 |
| 分配后续工作 | `pi_followup_task` / `followup-task` | 活动时加入当前 run；空闲时创建新 run，自动唤醒已卸载会话 |
| 取消当前任务 | `pi_interrupt_agent` / `interrupt` | 软中断任务与排队工作并尽量保留进程；无法确认退出时硬清理 |
| 显式卸载 / 清理旧实例 | 管理 `pi_close_agent` / `close` | 终止并核验进程组或 Windows Job，保留会话和结果 |

关键语义：

- **接受不等于消费**：活动输入的 `queued`/`consumed` 回执用于诊断，任务结束时未消费项标为 `not_consumed`。
- **软中断降级**：当 SDK 不在 streaming、原生预处理未退出、排入无法清除的 `nextTurn` custom 输入，或在 `rpc_timeout_seconds` 内未确认退出时，`pi_interrupt_agent` 会自动降级为核验硬清理（返回 `forced=true`）。中断与关闭均不回滚已产生的文件或外部副作用。
- **兼容管理接口**：`pi_send_input` 与 CLI `send`/`steer`/`follow-up` 保留显式管理调度语义（不在日常 MCP 发现目录中）。其中 `steer` 仅对活动任务生效，`follow-up` 排队为独立新 run，`send --interrupt` 先硬停止旧进程再以原会话启动新 generation。

## Close 与 Respawn

- **核验清理**：
  - Linux：guard 作为 subreaper 回收脱离进程组的 orphan 后代，并写入 `descendants_cleanup=verified` 证据。
  - Windows：guard 在启动 Pi 前加入独立 kill-on-close Job Object，结合进程创建时间排除 PID 复用。
  - 清理状态无法证实（`unknown`）时，保守标记为 `orphaned` 并拒绝自动恢复。
- **自动唤醒与 `respawn`**：
  - 状态为 `dormant`/`closed` 且 `cleanup=verified` 的 agent，可直接由 `pi_followup_task`/`pi_send_message` 自动唤醒（`generation` 递增）。
  - `respawn`（CLI 别名 `resume`）用于显式确保加载；若 worker 仍存活则返回 `already_running`（附带 `message` 会拒绝）。
  - 受管会话禁止扩展切换、fork、reload 或导航到其他 session。

## 等待、提问与父代理通知

### 等待模式

- `pi_wait_agent`（及 AGY 专属后台别名 `pi_wait_agent_background`）基于 daemon 事件条件阻塞，不轮询。
- `mode="any"`（默认）：任一选中 run 到达终态或提出问题即返回；适合并行协调，处理完就绪项后再等待剩余 run。
- `mode="all"`：等选中快照中的全部 run 到达终态（期间有失败/停止不会提前跳过其他任务；提问或超时仍会提前返回）。
- `timeout_seconds` 默认 `600`、上限 `3600`、`0` 只检查；取消等待不停止子代理。
- 省略 `run_ids`/`agent_ids` 时默认选中最早的最多 100 个活动或未交付 run。

### 结果交付与分页

- `wait` 整页结果正文共享 8 KiB UTF-8 预算，小结果优先完整返回；正文完整时无需再调 `pi_agent_result`。
- 出现 `has_more=true` 时，用返回的 `run.id` 和 `next_offset` 调用 `pi_agent_result` 翻页（`agent_id` 仅支持读取第一页）。`result_sha256` 对应完整结果文件。
- `wait` / `result` 成功写出并确认交付回执后自动消费终态关注（无需手工 ACK），结果文件继续保留供复读；`list` / `inspect` 不消费关注。
- 若存在未消费或失败的控制输入，`wait` / `result` 会附带 `input_issues` 摘要。

### 提问与回答

子代理可通过受管工具 `ask_parent` 或 Pi 扩展 UI 请求暂停并等待父代理决策；`wait` 在 `questions` 中返回问题详情，父代理调用 `pi_answer_agent` 显式回复。

### 父代理异步唤醒

- **Codex**：通过 MCP `_meta.threadId`（或 CLI `CODEX_THREAD_ID`）绑定父会话。任务终态或提问时通过 `codex queue --thread ...` 入队提醒；若原父会话先通过 `wait`/`result` 读取结果，则通过 `codex app-server` 的 `thread/queue/delete` 撤回精确 `queued_id`。最多 4 个独立父会话并发投递，不确定提交永不盲重发。
- **Antigravity (AGY)**：调用方无父会话队列绑定，日常异步唤醒由 AGY 原生后台工具 `pi_wait_agent_background`（`background: "always"`）承担。
