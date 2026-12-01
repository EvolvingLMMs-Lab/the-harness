---
agent: patch
---
`the-harness ghost delete` (and `Agent.delete()`) now delegates to a running local session host to close the identity's live `Life` before removing its folder, fixing `PermissionError: [WinError 32]` on `.life.lock` on Windows and preventing zombie lives on Unix.
<!-- zh -->
`the-harness ghost delete`（及 `Agent.delete()`）现会在删除前通知本地运行中的会话主机先关闭该身份的常驻 `Life`，修复 Windows 下因 `.life.lock` 被占用导致的 `PermissionError: [WinError 32]` 崩溃，并避免 Unix 下遗留僵尸 `Life`。
