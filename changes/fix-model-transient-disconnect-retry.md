---
core: patch
---
Model requests now retry transient HTTP/SSE disconnects, truncated stream chunks, and empty completion choice frames with jittered backoff and up to four default retries.
<!-- zh -->
模型请求现在会以带抖动退避和默认最多 4 次重试的方式，自动重试瞬时 HTTP/SSE 断连、截断的流式 JSON 分块以及空的完成选项响应。
