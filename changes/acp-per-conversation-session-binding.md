---
core: patch
external-agents: patch
---
Bind ACP model session handles 1:1 to each conversation (`conversation.json` `backend_session`) instead of a fixed-size global session pool, and release only the conversation's own session via ACP `session/close` when a hibernating `TaskRun` exits on a shared model (without killing the shared ACP process or evicting dormant chats).
<!-- zh -->
将 ACP 会话句柄改为与每个对话的 `conversation.json` 一对一绑定（移除全局固定数量淘汰池），并在常驻对话休眠或关闭时仅通过标准 `session/close` 释放当前对话自身会话、不再误杀共享的 ACP 进程，保证任意多后台任务或重启后仍能通过 `session/resume` 精准恢复原会话。
