---
external-agents: patch
---
Fix Antigravity (`agy`) Tier 2B pre-tool hook installation and payload parsing to match Antigravity's official `.agents/hooks.json` contract (top-level named hook key with `PreToolUse` and seconds timeout, `toolCall` camelCase protojson extraction, `~/.agents` home-dir isolation, and `default_api:mcp_harness-host_*` host-bridge exemption) while keeping Gemini CLI on `.gemini/settings.json` (`BeforeTool`).
<!-- zh -->
修复 Antigravity（`agy`）Tier 2B pre-tool hook 的安装路径、配置格式与载荷解析，对齐官方 `.agents/hooks.json` 规范（顶层具名 hook 键、`PreToolUse` 与秒级超时、`toolCall` camelCase protojson 提取、`~/.agents` 主目录隔离以及 `default_api:mcp_harness-host_*` 宿主桥接工具豁免），同时保持 Gemini CLI 继续使用 `.gemini/settings.json`（`BeforeTool`）。
