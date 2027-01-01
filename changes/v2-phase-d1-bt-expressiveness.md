---
agent: minor
---

Implement Phase D1 Behavior Tree expressiveness and same-tick execution relay:
- Enrich `/Agent/黑板:同步观测` with authoritative canonical `source_path` and objective state indices (`paths`, `by_path`, `unread_paths`, `active_paths`, `alert_paths`, `changed_paths`, `removed_paths`) resolved strictly after clause 5.4 locality verification (discarding forged paths and resolving `removed_paths` solely from the prior verified local-field snapshot), plus persistent `clear_transient_state_keys` cleanup across ticks.
- Fix `world_overview.local_signal_objects` in `/Agent/行为树` (`tree_object.py`) so external local-field signal objects expose canonical `source_path`, `received_strength`, `payload`, and permission-checked `data` previews instead of always returning `[]`.
- Wire `skill` leaves in `build_v2_leaf_executor` to write JSON-normalized results back via `/Agent/黑板:写入状态` (`agent_state.skill_results`, honoring clause 1.7 permissions and clause 8.4 provenance) and refresh the live tick snapshot/view immediately for same-tick downstream `when`, `inject`, `$bb`, and `wake` consumers without affecting clause 9.3 effective-wake evaluation.
- Add `tests/test_world_phase_d1.py` (D1-T1..T7) and register it in `tools/dev_check.py`.
