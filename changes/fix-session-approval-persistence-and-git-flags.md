---
core: patch
agent: patch
---
Session-scoped approvals ("Allow for this session") now persist across host restarts, unblock concurrent pending requests of the same verb in the same chat, and classify `git` commands with global flags (such as `git -c ... push`) consistently with plain `git push`.
<!-- zh -->
「本会话始终允许」授权现已持久化保存以防宿主重启后失效，批准时会一并放行同一会话中已并发排队的同类请求，并统一识别带全局参数的 `git` 命令（如 `git -c ... push`）。
