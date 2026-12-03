# Troubleshooting

## 快速诊断

```bash
subagent-pi doctor
subagent-pi doctor --inheritance
subagent-pi daemon status
subagent-pi scope list
```

`doctor` 仅检查本地路径、配置、宿主继承与运行状态，不调用模型。

## 找不到 Pi

安装时传 `--pi "$(command -v pi)"`，或在 `~/.subagent-pi/config.toml`（Windows 为 `~/.local/state/subagent-pi/config.toml`）中设置绝对路径 `pi_command`。daemon 的 `PATH` 来自启动它的宿主（nvm 等环境下常与交互终端不同），修改配置后需重启 daemon。

## 自定义模型或扩展不可用

受管子代理默认加载 Pi 的 `ambient_extensions`。若自定义 provider 依赖某扩展，先确认它在普通 `pi` 中正常，再按需在 profile 中通过 `extensions = [...]` 显式列出；若无关扩展过多，可把该 profile 的 `ambient_extensions` 设为 `false`。认证、代理与模型请求由 Pi 负责。

## Builtin 工具面未生效

限制内建工具的 profile（如 `reader`）需要 `extensions/managed-surface.ts` 回读验证通过才会启动：

- `invalid_config`（缺少 `managed-surface.ts`）：安装文件不完整，请重新安装。
- `tool_surface_unavailable`：子 Pi 未加载该扩展（常见于 `pi_command` 指向了不支持扩展的包装器）。检查 `agents/AGENT_ID/stderr.log` 中是否有 `subagent-pi-surface applied ...`。
- `tool_surface_unapplied`：实际激活集合与 profile 不符，通常由其他扩展在启动时修改了工具集或 Pi 版本变更导致。

## 子代理用了错误的 Pi 配置目录

子 Pi 使用打开 scope 的客户端的 `PI_CODING_AGENT_DIR`（未设置即 `$HOME/.pi/agent`）。可在启动宿主前确认该环境变量，或在 `[profiles.<name>.env]` 中显式固定 `PI_CODING_AGENT_DIR`。

## 启动失败或无响应

查看状态目录下的 `daemon.log` 与 `agents/AGENT_ID/stderr.log`：

- 受管入口已将普通 stdout 重定向到 stderr；若扩展直接写原始 fd 导致协议帧损坏，会产生 `protocol_warning`。单帧超过 `8 MiB` 会触发子进程停止。
- 出现 `rpc_timeout` 时结果不确定，不要盲目更换参数重试；先查账本并用相同 `request_id` 核验。
- 磁盘繁忙或首次启动较慢时，可调大 `startup_timeout_seconds`。

## 宿主看不到工具或版本陈旧

- **Codex**：`0.8.0` 日常工具共 9 个（`pi_context`/`pi_send_input`/`pi_close_agent`/`pi_respawn_agent` 保留在显式管理面与 CLI）。升级后需按 [升级与移除](getting-started.md#升级与移除) 刷新 Codex 插件缓存并开启新会话，且避免与全局手工 MCP 重复注册。
- **Antigravity (AGY)**：`0.8.0` 日常工具共 10 个（额外包含后台等待 `pi_wait_agent_background`），服务名 `subagent-pi_pi`。升级后在 AGY 设置的 **MCP Servers** 中刷新服务。
  - 若长等待在 3 分钟（180s）被宿主中断，检查安装的 `mcp_config.json` 是否包含 `"timeoutSeconds": 3630` 并刷新服务。
  - 若调用提示缺少 `scope`，确认已在首次 `pi_spawn_agent(cwd=...)` 后将返回的 `scope` 显式传给后续调用。

## `wait` 立即返回

- 省略 `run_ids`/`agent_ids` 时，凡已完成但尚未成功交付的 run 会立刻返回；成功读完后自动消费关注，后续等待将跳过它们。`list`/`inspect` 不会消费关注。
- 显式传 `run_ids` 允许重复读取历史结果。
- 遇到 `notification_handoff_failed` 时，先用 `subagent-pi inspect AGENT_ID --scope SCOPE_ID --detail full` 查看通知错误；如需先读正文而不改变通知状态，使用 `subagent-pi result RUN_ID --scope SCOPE_ID --peek`。

## Writer conflict

同一或嵌套 `cwd` 下已有活跃或清理状态未核验的受管 writer。已结算的空闲冲突 writer 会在新 writer 准入时自动卸载；活跃任务请通过 `followup-task` 续接，或使用独立 git worktree（保留原 workspace scope，见 [Scope 与 worktree](lifecycle.md#scope-与-worktree)）。

## Permission denied / 沙箱限制

Unix socket / Windows Named Pipe 与状态目录为当前 OS 用户私有。若宿主沙箱拦截了本地 socket 访问或子进程启动，请在宿主权限策略中显式放行（AGY 可配 `mcp(subagent-pi_pi/*)`），不要关闭全局安全开关。

## Windows 原生启动失败

- 确认 Python、Node、官方 npm 版 Pi 和宿主均为原生 Windows 安装（勿把 WSL 路径传给 Windows 运行时）。
- 通过 `(Get-Command pi.cmd).Source` 定位入口；自定义 batch 包装器不受支持，请改写为显式可执行程序 + args。
- 若权限不足导致无法加入 Job Object 或验证 Named Pipe 对端，插件会明确拒绝启动而非降级。

## 真实模型冒烟测试

```bash
python3 scripts/live_smoke.py --allow-model-call
```

该脚本会使用临时目录启动一次只读 Pi 子代理验证真实模型链路（**可能产生费用**），结束后自动清理 worker，不修改真实仓库。
