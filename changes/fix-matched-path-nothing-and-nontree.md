---
agent: patch
---

Prevent silent `{"nothing": true}` suppression reflexes from overwriting `_last_matched_leaf` / `_last_matched_path` anchors in `Life._answer`, and stop non-tree wakes (`node=None`, e.g. `chat.child_done` or `resumed_after_restart`) from inheriting stale `_last_matched_path` entries in `Life._record_wake_trace`.
