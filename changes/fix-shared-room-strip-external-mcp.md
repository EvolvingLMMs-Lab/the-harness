---
core: patch
external-agents: patch
---
Shared multi-participant rooms now strip user-global and external-account MCP servers across Claude Code ACP, Codex ACP, other external ACP adapters, and native API runs, and hard-refuse non-host MCP calls at the L4 permission gate.
<!-- zh -->
多人共享房间现会在 Claude Code ACP、Codex ACP、其他外部 ACP 适配器与原生 API 运行时中剥离用户全局与外部账号 MCP 服务，并在 L4 权限闸门硬拦截非宿主机 MCP 调用。
