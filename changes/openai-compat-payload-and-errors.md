---
core: patch
---
Flatten text-only message part arrays to plain strings for non-cache-marked OpenAI-compatible endpoints, strip empty text blocks alongside non-empty parts, and raise provider HTTP error detail retention from 500 to 2000 characters so multi-branch validation errors are not truncated.
<!-- zh -->
对无需分块 `cache_control` 标记的 OpenAI 兼容接口将纯文本消息块数组展平为普通字符串、移除与其他内容并存的空文本块，并将提供商 HTTP 错误详情截断上限从 500 提升至 2000 字符，避免校验报错丢失关键分支信息。
