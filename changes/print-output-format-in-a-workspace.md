---
core: patch
---
`the-harness -p --output-format json` prints the result object when the question is answered in a workspace or by a connected agent (`--workspace`, `--agent`), where it printed the bare answer, and `stream-json` ends with that object after the records.
<!-- zh -->
问题在工作区里或由接入的 agent 回答时（`--workspace`、`--agent`），`the-harness -p --output-format json` 输出结果对象，不再只输出答案本身；`stream-json` 在各条记录之后以这个对象结尾。
