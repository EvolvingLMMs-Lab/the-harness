---
core: patch
external-agents: patch
---
Fix two live shared-room blockers on Windows and Codex ACP:
- Guard POSIX-only `os.getuid()` in `isolation.hidden_roots()`, normalize Windows paths in `install_file_guard()`, avoid invoking Linux `unshare` on non-Linux hosts (`sandbox_available()`), and use `isolation = "auto"` for shared-room / non-owner `TaskRun` sessions so Windows native agents start cleanly with in-kernel isolation guards.
- Recognize dot-separated Codex ACP host bridge tool names (`mcp.harness-host.<tool>`) and `rawInput.server == "harness-host"`, correlate `toolCallId` from `session/update` (`tool_call`) into `session/request_permission` and `elicitation/create`, and apply the unified L4 host-bridge authority matrix to Codex ACP MCP tool approvals.
