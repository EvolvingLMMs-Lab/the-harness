---
core: patch
---
HTML-escape OAuth loopback callback responses with a restrictive CSP, validate that discovered OAuth metadata and endpoints use `http://` or `https://` schemes, use constant-time `state` comparison, and close the loopback socket if client registration fails.
<!-- zh -->
对 MCP OAuth 本地回调页进行 HTML 转义并添加严格 CSP，校验所有发现的 OAuth 元数据与端点仅允许 `http://`/`https://` 协议，使用恒定时间比对 `state`，并在客户端注册失败时关闭监听套接字防止泄漏。
