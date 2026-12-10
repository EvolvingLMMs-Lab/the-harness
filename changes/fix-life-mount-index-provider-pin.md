---
agent: patch
---
A dropped `Life` no longer stays pinned alive by its identity's memory-mount-index callback, so its `sessions/chats.db` connection is released once nothing else references it instead of lingering open (causing `WinError 32` on Windows teardown).
<!-- zh -->
修复已释放的 `Life` 仍被其 identity 持有的记忆挂载索引回调强引用、导致 `sessions/chats.db` 连接无法释放（在 Windows 上表现为清理时的 `WinError 32`）的问题。
