---
agent: patch
app: patch
---

Align optimistic user messages and attachment rendering end-to-end across draft and active chats: pass `client_id` through `/api/agent/say` and `/api/agent/steer` onto persisted `user` records for exact acknowledgement, keep image attachments in the `.msg-att-images` slot regardless of URL readiness instead of degrading into file cards, hand off local blob preview URLs until server images finish preloading, and reset uploaded draft attachment state on partial upload failure.

<!-- zh -->

端到端对齐乐观用户消息与附件渲染（参考 T3 Code / OpenCode）：通过 `/api/agent/say` 与 `/api/agent/steer` 透传 `client_id` 并持久化到 `user` 记录以实现精确对账去重；图片附件严格按类型固定在 `.msg-att-images` 槽位展示，不再因缺少 URL 退化为气泡内文件卡片；引入本地 Blob 预览交接（handoff）待服务端图片预加载完成后再释放；并在草稿多附件部分上传失败时重置临时附件状态。
