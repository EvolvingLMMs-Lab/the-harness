---
mcp-server: patch
---
`the-harness mcp serve` answers a message that has neither a method nor a result or error with an invalid-request error (-32600) instead of leaving the caller waiting.
<!-- zh -->
`the-harness mcp serve` 收到既没有 method、也没有 result 或 error 的消息时，现在返回 invalid request 错误（-32600），不再让调用方一直等待。
