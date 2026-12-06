---
agent: minor
---

Unified Self v4 wrap-up and fresh-identity readiness:
- Stamp host-authoritative memory `provenance` (`owner_verified` / `own` / `peer`) and `recorded_at`, plus a quarantined `proposed` candidate memory queue (`op=propose|list_proposed|promote|discard` on `life__remember`, L4-gated in shared rooms and surfaced in private `life__state` and turn context).
- Automatically wire `task_id`-bound sub-windows to `TaskBoard` (`running` on start, scrubbed bounded `result_summary` + host `last_reported_at` on finish, fail-closed on revocation/`auth_rev` drift), attach host-stamped `stamped_time` and bounded `result_summary` to `room.handoff`, and fix cross-restart sub-window resumption so `chat.child_done` reliably wakes the parent chat once.
- Synchronize `CommonsSpace` rooms across processes under the per-room file lock, add non-blocking `tree_evolve` warnings when a pure event-gated `inject` leaf has no matching enabled wake/dispatch branch, and bootstrap the 4-plane Git Behavior Tree immediately in `state.create()` for new identities.
