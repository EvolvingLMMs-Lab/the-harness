---
external-agents: patch
---
`/sessions` and `the-harness sessions` count the turns an ACP agent such as Codex answered under spent. Before, such a session always showed `0 calls`, while `/usage` counted one call for each turn. A session that goes on with `--session` or `--continue` keeps its count.
<!-- zh -->
`/sessions` 和 `the-harness sessions` 的 spent 一栏现在会统计 Codex 等 ACP agent 回答过的轮次。以前这类 session 一直显示 `0 calls`，而 `/usage` 里每一轮记一次调用。用 `--session` 或 `--continue` 接着做的 session 保留原有的计数。
