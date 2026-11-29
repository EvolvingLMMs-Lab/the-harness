---
core: patch
external-agents: patch
agent: patch
---
Eliminate residual `AcpModel` fallbacks on thin-client ACP backends: verify ACP connections via zero-token protocol handshake in `onboarding.tryout`, run `/compact` natively inside the active ACP session, sync native ACP `session_info_update` titles, and skip background `AcpModel` learning batch calls when no HTTP/local `learning.review_model` is configured.
<!-- zh -->
清理薄客户端 ACP 后端下残留的 `AcpModel` 旁路调用：首次连接校验改走零 Token 消耗的 ACP 协议握手、`/compact` 优先透传原厂原生命令并在当前 ACP 会话内完成、自动同步 ACP `session_info_update` 标题，且在未单独配置 HTTP/本地 `learning.review_model` 时不再后台拉起 `AcpModel` 批处理。
