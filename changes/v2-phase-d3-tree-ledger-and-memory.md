---
agent: minor
---

Implement Phase D3 transparent behavior tree & execution ledger perception, memory/context separation, and objective protocol documentation:
- Add backward-compatible `trigger_paths: tuple[str, ...] = ()` to `ExecutionTraceRecord` in `packages/agent/harness_agent/world/adaptation_types.py` and populate it objectively from verified `local_field.changed_paths` in `packages/agent/harness_agent/world/agent_objects.py`.
- Add explicit soft seed node `inject_tree_ledger` (`order=35.0`, between `inject_dynamics` and `inject_world_overview`) to `V2_T_MIN_NODES` and register it in `V2_DEFAULT_INJECT_NODE_NAMES` in `packages/agent/harness_agent/tree/tree_git.py`.
- Implement permission-gated `_collect_tree_and_ledger_summary` in `packages/agent/harness_agent/world/tree_object.py` to inject compact behavior tree structure/weights/uses, recent execution ledger statistics (including `zero_model_ratio`, `effective_rate`, and `repeated_paths`), and conservation load through explicit `/Agent:写入上下文` calls, and replace `world_overview.memory.recent_records` body dumping with index-only `record_index` (`key` + `tags`, zero body leakage).
- Expand `NEUTRAL_PROTOCOL_PROMPT` in `packages/agent/harness_agent/world/codex_backend.py` with purely objective Behavior Tree execution mechanics, `when` predicate syntax, blackboard paths, complete `/Agent/行为树` program parameters (including `回滚提交: {"commit_ref": "<sha>"}`), 6 v2 leaf `do` formats, and `trigger.kind` definitions with zero behavioral nudges, and feed subprocess stdin asynchronously so >4KB prompts never block `ProcessTree` cancellation or timeouts on Windows.
- Add `tests/test_world_phase_d3.py` (D3-T1..T7) and register `"test_world_phase_d3"` in `tools/dev_check.py`.
