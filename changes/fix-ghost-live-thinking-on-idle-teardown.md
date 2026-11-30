---
agent: patch
---

Prevent idle `TaskRun` hibernation teardown (`span_start(lane="env", name="outcome")`) from flushing stale thought from a completed turn or fabricating a ghost `live` entry that leaves the UI stuck on "Thinking" indefinitely.

<!-- zh -->

修复 `TaskRun` 空闲休眠收尾触发 `span_start(lane="env", name="outcome")` 时，把上一轮已结束对话的残留思考误刷成孤立 `task_step` 并写入幽灵 `live` 状态、导致前端永久显示「思考中」的问题。
