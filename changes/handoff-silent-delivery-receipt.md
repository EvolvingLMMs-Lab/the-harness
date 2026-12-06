---
agent: minor
---

Push silent `handoff_status` (`delivered` / `skipped` / `invalidated`) receipts back to the originating private chat over SSE when a queued private-to-room handoff resolves, without waking the model, incrementing unread counts, or modifying sidebar previews.
