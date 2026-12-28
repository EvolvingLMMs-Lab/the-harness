---
agent: patch
---
A usage request that is refused for its days or its range leaves the 24-hour limit as it was. Before, `the-harness usage --limit none --from 2026-02-30` reported the wrong day and removed the limit all the same, and so did a request to `/api/agent/usage` with a `limit` and a wrong `range`.
<!-- zh -->
因日期或范围有误而被拒绝的用量请求不再改动 24 小时上限。以前 `the-harness usage --limit none --from 2026-02-30` 报日期错误的同时仍然取消了上限，带 `limit` 和错误 `range` 的 `/api/agent/usage` 请求也一样。
