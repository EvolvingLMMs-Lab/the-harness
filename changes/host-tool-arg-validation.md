---
core: patch
agent: patch
---
Host tool calls are validated against their declared schema before dispatch. A call with unexpected, missing, or invalid fields returns a structured error naming the unexpected and valid fields instead of leaking a raw Python `TypeError`, so the model can correct itself in the same turn.
<!-- zh -->
宿主工具调用在分发前会按其声明的 schema 校验。字段多余、缺失或无效的调用会返回结构化错误，列出多余字段与有效字段，而不再泄漏原始的 Python `TypeError`，模型可在同一轮内自行修正。
