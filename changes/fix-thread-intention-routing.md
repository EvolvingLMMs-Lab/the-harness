---
agent: patch
---

Route explicit timed and follow-up intentions created inside an active private `new` thread back to their originating thread (when not delegating to a different place), while keeping passive world events, idle wakes, and calendar entries scoped to canonical `place` / `main` chats.
