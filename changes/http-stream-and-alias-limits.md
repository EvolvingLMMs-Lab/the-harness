---
core: patch
---
End `/api/stream` SSE responses promptly when a host conversation reaches a terminal state without a summary file, and apply package `api_limits` to `api_aliases` routes such as `/api/ghost/attach`.
<!-- zh -->
修复宿主对话进入终态且未生成 summary 文件时 `/api/stream` SSE 流无法结束的问题，并让 `api_limits` 同样作用于 `api_aliases` 别名路由（如 `/api/ghost/attach`）。
