---
core: patch
---
Usage counts a call under your own plan as a plan call everywhere. Before, `today` and `week` in the usage JSON counted the same calls as `unpriced_calls` that `days` counted as `plan_calls`, and `the-harness usage` and the status line of the terminal chat reported them as calls without a price. `today` and each day of `week` now have `plan_calls` too.
<!-- zh -->
用量统计里，订阅计划下的调用在所有地方都算作订阅调用。以前同一批调用，用量 JSON 的 `days` 记在 `plan_calls` 里，`today` 和 `week` 却记在 `unpriced_calls` 里，`the-harness usage` 和终端聊天的状态栏也把它们报成没有价格的调用。现在 `today` 和 `week` 的每一天也有 `plan_calls`。
