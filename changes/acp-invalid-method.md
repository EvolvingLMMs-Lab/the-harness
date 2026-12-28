---
acp: patch
---
`the-harness acp` answers a request whose method is not a string with an invalid-request error (-32600) and keeps the editor's connection open instead of exiting.
<!-- zh -->
`the-harness acp` 收到 method 不是字符串的请求时，现在返回 invalid request 错误（-32600）并保持与编辑器的连接，不再退出。
