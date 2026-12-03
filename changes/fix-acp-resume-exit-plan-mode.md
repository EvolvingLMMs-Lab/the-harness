---
external-agents: patch
---
Resumed ACP sessions that were previously stuck in vendor `plan` mode (such as legacy Claude Code Commons sessions or chats switched back out of plan mode) are now automatically reset to `default` mode when `plan` mode is not requested.
<!-- zh -->
修复了恢复历史 ACP 会话（例如此前被切入 Claude Code 计划模式的公共空间会话，或已退出计划模式的对话）时仍停留在 `plan` 模式的问题：未显式要求计划模式时会自动重置回 `default` 模式。
