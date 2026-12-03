# Sources and references

Protocol, host packaging, and design references used by this implementation (not runtime network dependencies):

- **Codex plugins & MCP**:
  - https://developers.openai.com/plugins/build/plugins
  - https://developers.openai.com/codex/plugins
  - https://developers.openai.com/codex/mcp
- **Antigravity (AGY) plugins & MCP**:
  - https://antigravity.google/docs/plugins
  - https://antigravity.google/docs/build-plugins
  - https://antigravity.google/docs/mcp
- **MCP & Pi SDK**:
  - MCP transports: https://modelcontextprotocol.io/specification/2025-06-18/basic/transports
  - Pi RPC & CLI: https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/rpc.md
  - Pi CLI session resolution: https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/main.ts
- **Design inspiration**:
  - https://github.com/nicobailon/pi-subagents/tree/1a7101e69c3fb140cdc8a96551c50c40089a85f7 (informed the distinction between queued/consumed steering, session exclusivity, process-group verification, completion receipts, and bounded inspection; independently implemented without vendoring its code).

This repository ships dual-host manifests (`.codex-plugin/plugin.json`, `.antigravity-plugin/plugin.json`, and portable root `plugin.json`) with zero hooks. Pi, Codex, and Antigravity remain separately installed programs under their own licenses.
