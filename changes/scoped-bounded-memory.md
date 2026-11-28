---
agent: minor
app: minor
---
Long-term memory now isolates project entries from global entries, caps the hot slice injected into each turn (with `recall` search across overflow and archived entries), deduplicates during quiet review, and consolidates stale or duplicate memories during nightly dreaming.
<!-- zh -->
长期记忆现在支持按项目与全局隔离，每轮对话仅注入有界热记忆（超出部分与已归档记忆可通过 `recall` 按需检索），后台静默复盘会自动查重并按项目落盘，夜间 `dream` 会合并重复并归档过时记忆。
