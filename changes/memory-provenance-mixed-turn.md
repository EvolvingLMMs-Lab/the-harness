---
agent: patch
---

Fail closed shared-room memory provenance in `_compute_memory_provenance`: when `source_message_id` is omitted in a shared room, require all active turn events to be owner-authored and reject turns containing non-owner, non-self `passive_context` messages so peer messages cannot piggyback into `owner_verified`.
