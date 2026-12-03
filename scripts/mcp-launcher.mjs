#!/usr/bin/env node
/** Cross-platform MCP stdio launcher for Antigravity plugins.
 * Resolves Python 3.11+ without writing anything to stdout (protocol-only). */
import { spawn, spawnSync } from "node:child_process";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const PLUGIN_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ENTRY = join(PLUGIN_ROOT, "bin", "subagent-pi");
const IS_WINDOWS = process.platform === "win32";
const VERSION_CHECK = "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)";

function resolvePython() {
  const explicit = process.env.PI_AGENTS_PYTHON;
  const candidates = explicit
    ? [[explicit, []]]
    : IS_WINDOWS
      ? [["python", []], ["py", ["-3"]], ["python3", []]]
      : [["python3", []], ["python", []]];
  for (const [cmd, prefix] of candidates) {
    const check = spawnSync(cmd, [...prefix, "-c", VERSION_CHECK], {
      stdio: "ignore",
      timeout: 5000,
      windowsHide: true,
    });
    if (!check.error && check.status === 0) return [cmd, prefix];
  }
  const detail = explicit
    ? `PI_AGENTS_PYTHON (${explicit}) is not a runnable Python 3.11+ interpreter`
    : "Python 3.11+ was not found on PATH (tried " + candidates.map(([c, p]) => [c, ...p].join(" ")).join(", ") + ")";
  process.stderr.write(`subagent-pi mcp-launcher: ${detail}\n`);
  process.exit(1);
}

const [pythonCmd, prefixArgs] = resolvePython();
const env = { ...process.env };
if (IS_WINDOWS && !env.PYTHONUTF8) env.PYTHONUTF8 = "1";

const child = spawn(pythonCmd, [...prefixArgs, ENTRY, "mcp", ...process.argv.slice(2)], {
  stdio: "inherit",
  env,
  windowsHide: true,
});

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => {
    if (!child.killed) {
      try { child.kill(sig); } catch {}
    }
  });
}

child.on("error", (err) => {
  process.stderr.write(`subagent-pi mcp-launcher: failed to start Python: ${err.message}\n`);
  process.exit(1);
});

child.on("exit", (code, signal) => {
  if (signal) process.kill(process.pid, signal);
  process.exit(code ?? 1);
});
