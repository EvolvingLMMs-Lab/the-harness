---
external-agents: patch
---
Enforced `bridge_allowed` in `AcpConversationRun._resolve_permission` so owner-authority worker sessions reject non-whitelisted `harness-host` MCP tools instead of auto-allowing them.
