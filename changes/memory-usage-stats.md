---
agent: patch
---
Memory now records when each entry was last really used: when a Behavior Tree branch mounts it into a real turn, or when a memory search returns it, at most once an hour per entry (`memory/.usage.json`). Background review and dreaming see each entry's `age_days`, `idle_days` and `uses` next to its size, so stale entries can be told from live ones when cleaning up. Nothing is deleted automatically.
<!-- zh -->
记忆现在会记录每一条最后一次真正被用到的时间：被行为树的枝条挂进真实的一轮，或被记忆搜索搜出来，同一条每小时最多记一次（`memory/.usage.json`）。后台复盘和整理时，每条除了字数，还能看到 `age_days`、`idle_days` 和 `uses`，清理时能分出哪些过时、哪些还在用。不会自动删除任何条目。
