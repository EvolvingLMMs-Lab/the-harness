---
agent: patch
---

Fix session-side `waiting_on_me` relay clearing on own `commons.reaction` events, preserve legacy `updated` timestamps as `recorded_at` during `move_memory()` and `promote_proposed_memory()`, and align `compute_hot_view_pressure_detail()` with `memory_context()`'s 4,000-char no-place vs 8,000-char place/Commons room hot budgets.
