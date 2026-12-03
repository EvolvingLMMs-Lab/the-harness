---
agent: patch
---

Fix an infinite `active_idle` wake loop on pre-existing Format-8 agent identities upgraded across PR #363:

- Auto-migrate unmodified legacy Format-8 builtin control nodes (`active_idle`, `thought_momentum`, `quiet_review`, `dreaming`, `unhandled_world`) on `Tree` startup from `tree_git.CANONICAL_CONTROL_NODES` in one idempotent Git commit while preserving `enabled` flags and custom nodes.
- Enforce a rising-edge idle-settle invariant in `Life._run()`: any zero-event situation-driven autonomous wake (`job.kind == "wake"`, `whose == "own"`, `not events`) that finishes with zero substantive work latches `_idle_settled = True` even if `settle_on_quiet` was omitted.
