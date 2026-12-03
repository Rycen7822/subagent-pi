# Architecture

## 总体链路

```text
Codex / Antigravity -> MCP stdio adapter --+
                                           +-> Unix socket / Named Pipe -> daemon -> guard -> SDK child -> Pi SDK
Human / Script ------> CLI ----------------+                 |
                                                             +-> SQLite (WAL) + session / result files
```

运行时基于 Python 3.11+ 与 Node.js 标准库，直接加载用户已安装的 Pi ≥0.99.1 公开 SDK，不引入额外构建依赖。MCP 适配器实现 stdio 工具子集：`initialize`、`ping`、`tools/list`、`tools/call` 与 `notifications/cancelled`，支持协商协议版本 `2025-06-18`、`2025-03-26`、`2024-11-05`。

## 核心模块

| 边界 | 模块与职责 |
| --- | --- |
| 入口与 IPC | `cli.py`、`mcp.py` 共用 `schema.py` 与 `client.py`；`daemon.py` 持有单实例锁与连接生命周期；`scripts/mcp-launcher.mjs` 提供 AGY 跨平台 Python 启动 |
| 状态机协调 | `runtime.py` 负责锁、启动协调、终态结算与队列推进 |
| 持久化与投影 | `store.py` 管 SQLite WAL/FULL、幂等账本与结果事务；`views.py` 提供只读有界快照与 `wait` 条件 |
| 子进程与清理 | `worker.py`（JSONL RPC、启动交接与 readiness）、`worker_guard.py`（session 租约与后代回收）、`processes.py`、`windows.py` |
| 配置与多宿主继承 | `config.py` 生成启动 argv；`binding.py` 管 scope 绑定与启动计划；`inheritance.py` + `mcp_config.py` 处理 Codex 源；`agy_config.py` 处理 AGY 源（JSONC、插件、清单与安全边界） |
| 父代理通知 | `parent.py` 处理 Codex 队列投递（`codex queue`）与精确撤回（`thread/queue/delete`） |
| 受管 Pi 扩展 | `extensions/codex-mcp-bridge.ts`（动态注册 `codex_mcp` / `agy_mcp`）+ `extensions/mcp/{connection,stdio,http}.ts`；`managed-context.ts`（`SUBAGENT-PI.md`）；`managed-surface.ts`（内建工具面） |
| Pi SDK 入口 | `runtime/pi-sdk.mjs`、`runtime/task-queue.mjs`（串行输入与 AsyncLocalStorage 归属）、`runtime/protocol-output.mjs`（有界协议帧输出）、`runtime/bootstrap.mjs`（Windows Named Pipe bootstrap） |

依赖方向单向受控：`worker`、`binding`、`views`、`parent` 不反向导入 `runtime`；MCP wire 传输层不依赖 Pi 扩展 API。

## 数据模型与契约

- **表结构**：`scopes`、`agents`、`runs`、`requests`、`receipts`、`events`、`parent_notifications`。
- **Schema 迁移**：由 `store.py` 的 `MIGRATIONS` 按版本号递进升级（当前 **schema v8**，新增 `scopes.source_host` / `agy_home` / `agy_source`；IPC 协议 **v4**）。高于当前版本的数据库直接拒绝打开。
- **凭据隔离**：`scopes.base_env` 仅持久化非秘密基础环境键（`PATH`/`HOME` 等），敏感环境变量与 header 值仅驻留 daemon 内存和一次性私有 bootstrap 通道。
- **结果原子性**：结果正文先原子写入并 `fsync`，再以事务更新 `runs` 终态与 `parent_notifications`。
- **工具目录**：Codex 暴露 9 个日常 MCP 工具；AGY 额外暴露 `pi_wait_agent_background`（共 10 个，配置为 AGY 原生后台任务）。`pi_context`、`pi_send_input`、`pi_close_agent`、`pi_respawn_agent` 保留为显式管理调用与 CLI 命令。

## 平台与安全边界

- **Linux / WSL2**：Unix socket（目录 `0700`、socket `0600`、同 UID peer 校验），guard 启用 subreaper 回收 orphan 后代，bootstrap 通过私有匿名管道 FD 传输。
- **Windows 原生**：`windows.py`、`ipc.py`、`locks.py`、`stdio.py` 封装私有 DACL、Named Pipe 双向 SID 校验、进程创建时间与 kill-on-close Job Object；bootstrap 通过一次性私有 Named Pipe 并校验调用方 SID 与 Job 归属。
- **权限说明**：上述机制用于防串会话和精确进程清理，不是 OS 安全沙箱。受管子代理以当前 OS 用户权限运行，不继承 Codex 沙箱。

## 范围约束（有意不做）

不引入 hooks、宿主原生 `/agents` 注入、自动 review、工作流调度引擎、自动模型回退、worktree 自动管理或无限长度 transcript 转储。
