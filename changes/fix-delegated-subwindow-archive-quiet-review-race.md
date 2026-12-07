---
agent: patch
---
Avoid scheduling quiet learning reviews on ephemeral delegated sub-windows, safely cancel internal `review_only` wakes during `life__chat(op="archive")` without leaking review accounting, and ignore stale `chat_quiet` / `submit_quiet_review` triggers on archived windows.
<!-- zh -->
临时委派子窗口结束时不再排入静默复盘唤醒；`life__chat(op="archive")` 归档代理窗口时仅当窗口只有内部 `review_only` 复盘任务时安全取消并回收计数（保留真实运行中任务与主人已加入窗口的拦截）；已归档窗口忽略过期的 `chat_quiet` 与 `submit_quiet_review` 触发。
