---
agent: patch
---
Fix two `_idle_settled` latch leaks during quiet autonomous operation: `feed.new_item` polls absorbed by a Behavior Tree `nothing` branch no longer reset `_idle_settled` or bump activity timestamps, and read-only ACP host-bridge `task_step` rows (`mcp_harness-host_*` / bare `life__*`) are judged solely via their structured `action` records so quiet read-only wakes latch `_idle_settled` cleanly without polluting the action ledger.
<!-- zh -->
修复安静自主运行时的两处 `_idle_settled` 锁存泄漏：被行为树 `nothing` 分支吸收的 `feed.new_item` 轮询不再清除 `_idle_settled` 或刷新活跃时间戳；只读 ACP 宿主桥接 `task_step` 记录（`mcp_harness-host_*` / 裸 `life__*`）改为完全按结构化 `action` 记录判定，使只读安静唤醒能正常锁存 `_idle_settled` 且不污染个人行动账本。
