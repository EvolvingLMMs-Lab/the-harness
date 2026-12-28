---
core: patch
---
`the-harness -p --output-format stream-json` prints each message the agent sent as a line, `{"event": "reply", "text": ...}`, before the result. It printed the result only.
<!-- zh -->
`the-harness -p --output-format stream-json` 在结果之前，把 Agent 发出的每条消息各打印一行：`{"event": "reply", "text": ...}`。此前只打印结果。
