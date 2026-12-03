---
core: minor
agent: patch
---
Conversations now automatically compact context by default (at 80% of the model's context window when known from provider catalogs or ACP updates, else 150,000 tokens; set `compact_at_tokens = 0` to disable), prune old native tool outputs on cold caches, and recover transparently from HTTP 400 context-length errors via bounded chunked compaction. Failed turns no longer accumulate unsent wake messages, autonomous wake errors back off exponentially, `/compact` preserves tool-call pairs and chunks oversized histories, and context-length errors report an accurate `context_too_long` hint.
<!-- zh -->
对话现已默认开启自动上下文压缩（已知模型窗口时按 80% 比例触发，否则默认 150,000 tokens；设 `compact_at_tokens = 0` 可关闭），缓存冷后同时清理原生工具调用历史输出，并在遇到 HTTP 400 超长上下文报错时自动分块应急压缩并重试。失败轮次不再向历史雪球式追加未发送消息，自主唤醒连续报错改为指数退避，`/compact` 保持工具调用配对并支持超长历史分块摘要，超窗报错准确提示 `context_too_long`。
