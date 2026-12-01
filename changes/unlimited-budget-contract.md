---
core: patch
---
### Unified Unlimited-Budget Contract (`None`) & Non-Deadlocking `ThoughtQueue`

- **Single `None`-means-unlimited contract across all budget dimensions**: `TaskRun.seconds_left()` now returns `None` instead of `float("inf")` when `max_wall_seconds` is `0` or `None`, matching `calls` and `cost` in `delegation.left()` and eliminating non-JSON-compliant `inf` values that crashed `decision-tick` (`ValueError: Out of range float values are not JSON compliant: inf`) and left chats stuck in "Thinking".
- **Shared optional-timeout primitives (`harness.core.wait`)**: Added `cap_timeout()` and `time_expired()` consumed across `TaskRun`, `Thought`, `delegation`, `active` learning progress, and `fixtures.Budget`.
- **Fail-loud `ThoughtQueue._tick()`**: Unexpected errors inside the decision dispatcher now propagate to all active/pending thoughts and wake their waiters immediately instead of hanging conversations silently.

<!-- zh -->
### 统一“无上限 = None”预算契约并消除模型思考死锁

- **全链路统一以 `None` 表示无上限**：`TaskRun.seconds_left()` 在不限时改为返回 `None`（与 `delegation.left()` 中的 `calls`、`cost` 三维一致），彻底移除 `float("inf")` 哨兵，修复 `limits.max_minutes = 0` 下写入 trace 抛出 `ValueError: Out of range float values are not JSON compliant: inf` 导致 `decision-tick` 线程崩溃、对话永久卡在“思考中”的回归问题。
- **共享可选超时原语（`harness.core.wait`）**：新增 `cap_timeout()` 与 `time_expired()`，由 `TaskRun`、`Thought`、`delegation`、`active` 学习进度与 `fixtures.Budget` 统一消费。
- **`ThoughtQueue._tick()` 异常必唤醒契约**：调度线程发生未预期异常时立即回填错误并唤醒所有等待中的 `thought`，防止界面静默死等。
