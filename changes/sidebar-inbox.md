---
agent: minor
app: minor
core: patch
---

Replace the blind-jump approval bell with a Codex/T3-style sidebar Priority Inbox (`Ctrl+Shift+I`), wire live `waiting="approval"`, `approval_count`, `preview`, `needs_plan_approval`, and `last_error` fields into `Chats.listing()` across GUI/TUI/CLI, add an in-chat approval jump bar above the composer, tag autonomous approvals, and suppress redundant `approval.waiting` reminder noise in chat timelines.

<!-- zh -->

将左上角单点跳转铃铛升级为对标 Codex / T3 的侧栏优先事项收件箱（`Ctrl+Shift+I`），在后端 `Chats.listing()` 统一派生 `waiting="approval"`、`approval_count`、`preview`、`needs_plan_approval` 与 `last_error` 并同步至桌面端 / TUI / CLI，在输入框上方新增待批准快捷跳转条，标明自主运行审批来源并移除聊天流中重复的 `approval.waiting` 提醒噪音。
