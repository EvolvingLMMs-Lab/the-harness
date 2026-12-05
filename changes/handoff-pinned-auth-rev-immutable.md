---
agent: patch
---

Make host-pinned private-to-room handoff `task_id` and `expected_auth_rev` immutable in `_prepare_task_commons_send`, immediately invalidate pending handoffs on `auth_rev_mismatch` or `task_revoked` (with restart-safe persistence via `experience.jsonl`), and propagate `handoff_invalidated` / `handoff_task_mismatch` as structured tool results.
