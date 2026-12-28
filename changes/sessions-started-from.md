---
core: patch
---
The from column of `/sessions` and `the-harness sessions`, and `frontend` in their JSON, say what started a session: `terminal` for the terminal chat, `run` for `the-harness run` and `-p`, `rpc` for `the-harness run rpc`. Before, all of these were listed as `app`.
<!-- zh -->
`/sessions` 和 `the-harness sessions` 的 from 一栏以及 JSON 里的 `frontend` 现在写明 session 是从哪里开始的：终端聊天是 `terminal`，`the-harness run` 和 `-p` 是 `run`，`the-harness run rpc` 是 `rpc`。以前这些都显示为 `app`。
