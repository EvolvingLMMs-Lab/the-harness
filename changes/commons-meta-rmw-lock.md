---
agent: patch
---
Fix Commons room settings lost when two processes change them at once: each process wrote its whole cached copy of `rooms.json` back, so a room another process had just created, a member it had just added, or a raised deletion high-water mark could vanish, and a later message could reuse a deleted message's seq. Every room-settings change now reads the latest `rooms.json`, changes it and writes it back while holding the cross-process lock, and a room's high-water mark is never lowered by a stale copy.
