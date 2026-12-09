---
core: patch
---

Preserve the main model's KV-cache prefix (`system_extra`, active `tools`, and prior-turn reasoning stripping) during background and synchronous context compaction, and align `Thought._complete()` option forwarding (`cancellation` and `tools`) with `TaskRun._complete()` for wrapped chat models.
