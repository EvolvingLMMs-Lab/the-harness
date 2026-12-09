---
core: patch
---
Ignored data-less SSE events (such as `event: ping\n\n`) in `read_sse()` and skipped empty data payloads in `_read_sse()` to prevent `JSONDecodeError` stream aborts, and preserved streamed `annotations` (`url_citation`) in `_read_sse()`.
