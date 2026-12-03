# Testing

## 离线自动测试

```bash
python3 -m pip install -r tests/requirements.txt
python3 scripts/validate_package.py
python3 -m unittest discover -s tests -v
npm run setup
npm run typecheck
```

若本机安装了 Antigravity CLI，可同步校验插件清单：

```bash
agy plugin validate .
```

默认离线套件不发起任何模型请求，覆盖：

- **MCP / CLI / IPC 边界**：Codex（9 工具）与 AGY（10 工具 + 共享进程 scope 隔离 + 首次 spawn 重试幂等 + `pi_wait_agent_background`）、schema 契约（`jsonschema` 独立校验）、背压、半帧取消与交付回执。
- **生命周期与恢复**：软/硬中断、空闲自动卸载、模型静默计时、并行 `any`/`all` 等待、daemon 崩溃对账与 SQLite schema 迁移（v1 → v8）。
- **多宿主继承与安全边界**：Codex TOML 与 AGY JSONC/插件/清单继承、工作区插件 MCP 拒绝自动执行、递归守卫、sibling worktree 发现、`codex_mcp` / `agy_mcp` 桥接与 stdio/HTTP 协议协商。
- **Node 队列与输出通道**：`tests/task-queue.test.mjs` 与 `tests/protocol-output.test.mjs`（由 Python 套件一并执行）。

> 注：`tests/test_bridge_host.py` 依赖本机已安装的标准 Pi 发行版目录（或 `npm ci` 依赖）；未检测到时会自动 skip。

## 隔离 Pi SDK 进程测试（离线 mock provider）

```bash
SUBAGENT_PI_LIVE_PI=1 python3 -m unittest discover -s tests -v
```

兼容基线为官方 Pi ≥0.99.1（可用 `SUBAGENT_PI_LIVE_PI_BIN` 指定另一份安装）。测试隔离 `HOME`、`PI_CODING_AGENT_DIR`、工作区与 daemon，使用离线 mock provider（禁用真实网络请求），覆盖真实 Pi SDK 生命周期、原生 steering、扩展输入、UI 确认与 builtin 工具面回读。

## 打包校验

```bash
mkdir -p .work/package
python3 scripts/package.py --output .work/package/subagent-pi.zip
python3 -m zipfile -t .work/package/subagent-pi.zip
sha256sum -c FILES.sha256
```

`scripts/package.py` 生成确定性 ZIP 并刷新 `FILES.sha256`（不包含 `.work/`、`node_modules/` 等本地目录）。CI 会检查 `FILES.sha256` 与实际发布文件集完全一致。

## CI 矩阵

- **Python core**（Ubuntu 24.04，Python 3.11 / 3.14）：`validate_package.py` 与默认离线套件。
- **Pi bridge & package**（Ubuntu 24.04，Python 3.11，Node 22.19.0，Pi 0.99.1）：`npm run typecheck`、完整 `SUBAGENT_PI_LIVE_PI=1` 套件、`test_bridge_host`、ZIP 打包与 `FILES.sha256` 一致性检查。
- **Windows native**（Windows，Python 3.11，Node 22.19.0，Pi 0.99.1 / 1.4.0）：`test_windows`、`ShipManifest`、`test_v2`、`ParentNotifications`、`LivePiLifecycleTests` 与打包校验。

## 可选本地联调（需显式开启）

- **真实模型冒烟（可能产生费用）**：`python3 scripts/live_smoke.py --allow-model-call`
- **Codex 父唤醒集成（本地 mock 模型）**：`SUBAGENT_PI_LIVE_CODEX=1 PYTHONPATH=tests python3 -m unittest test_parent_live`
- **Codex 310 秒长等待集成（无模型调用）**：`SUBAGENT_PI_LIVE_CODEX_WAIT=1 PYTHONPATH=tests python3 -m unittest test_wait_live`

## Windows 原生本地测试

在 PowerShell 中：

```powershell
$env:SUBAGENT_PI_LIVE_PI = '1'
$env:PYTHONPATH = 'tests'
python -m unittest test_windows test_package.ShipManifest test_v2 test_parent.ParentNotifications test_transport.LivePiLifecycleTests -v
```

需要指定独立 npm Pi 安装时，设置 `$env:SUBAGENT_PI_LIVE_PI_BIN`。
