---
core: patch
---
Fix a `TypeError` (`NoneType - float`) in precomputed context compaction for interactive and resident conversations with unlimited wall time (`max_wall_seconds` unset or `0`), where `Thought.deadline` is `None`, and cancel in-flight precomputed compaction requests immediately on `TaskRun.cancel()` / `close()` so stopping a turn never hangs waiting on a background summary.
<!-- zh -->
修复无墙钟上限（`max_wall_seconds` 未设置或为 `0`）的交互/常驻对话在触发预计算上下文压缩时，因 `Thought.deadline` 为 `None` 导致 `TypeError: unsupported operand type(s) for -: 'NoneType' and 'float'` 并在后续唤醒中持续循环报错的问题；同时在 `TaskRun.cancel()` / `close()` 时立即取消进行中的预计算压缩请求，避免停止轮次时卡住等待后台摘要。
