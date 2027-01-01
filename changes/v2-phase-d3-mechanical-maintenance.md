---
agent: minor
---

Implement Phase D3 mechanical-first Behavior Tree self-maintenance closure, memory index separation, objective protocol calibration, and Windows >4KB async stdin fix:

## Key Changes

1. **Pluggable Mechanical Tree Self-Maintenance (`packages/agent/harness_agent/world/tree_maintenance.py`)**:
   - Added `TreeMaintenancePolicy` protocol, `NullTreeMaintenancePolicy` contrast swap, `MechanicalTreeMaintenancePolicy`, `MaintenanceAction`, and `MaintenanceReport` (clause 9.5 zero-coupling replaceable boundary).
   - Reused `harness_agent.tree.evolution` pure validators/planners (`validate_generalizable_predicate`, `has_specific_constraint`, `check_irreversible_effects`, `replay_predicate_check`, `plan_counterexample_split`, `select_prunable_soft_leaves`, `BLANK_MODEL_SYSTEM_PROMPT`, `build_split_counterexample_prompt`) and `harness_agent.tree.settlement` (`EvolutionSettler` / `PendingWake` one-shot episode claiming, without legacy runtime coupling).
   - Implemented 4 deterministic mechanical operators strictly routed through `/Agent/行为树` object permissions and native Git commits:
     1. **Zero-model noise absorption** (`nothing` + `wrap`): wraps passive wake leaves on repeated redundant wakes over generalizable paths (generalizing ephemeral IDs to `<parent>/*`, never silencing `dynamics_flip` or pathless triggers).
     2. **Zero-model-first counterexample splitting**: derives v2 blackboard discriminating predicates (`local_field.by_path.<p>.state`, categorical `summary.<k>`, alert/unread/active/changed paths, trigger scalars) verified by `evolution.plan_counterexample_split`; falls back to a stateless, persona-free blank-model JSON call only when mechanical inference cannot separate positive and counterexample views, still gated by `plan_counterexample_split`.
     3. **Zero-model memory `inject` & Gate-0-safe read-only `skill` solidification**: automatically solidifies repeated memory reads (`memory_keys`) and allowlisted read-only world program calls (`SAFE_READONLY_WORLD_PROGRAMS`) under `context_assembly` strictly before `inject_world_overview`, with double-locked Gate 0 rejection of all irreversible/side-effect programs.
     4. **Zero-model dead-leaf pruning**: invokes `evolution.select_prunable_soft_leaves` on stored (non-recovered) empirical weights while protecting all `V2_T_MIN_NODES` seed nodes and `hard` nodes.

2. **Runtime & Agent Integration (`adaptation_types.py`, `agent_objects.py`, `runtime.py`, `__init__.py`)**:
   - Added backward-compatible `trigger_paths` to `ExecutionTraceRecord`.
   - Added `"args"` to single-step `agent_wake_oracle` `call_results` (matching multi-step receipts).
   - Scheduled `maintenance_policy.on_decision_settled(...)` strictly after clause 9.3 wake effectiveness judgment and trace recording so mechanical mutations never alter locked `wake_effective` or `tree_evolved_by_oracle`.
   - Exposed `AgentWorldRuntime.run_tree_maintenance(...)` and `AgentWorldRuntime.handle_counterexample_split(...)` through `/Agent:维护行为树` and object permissions.

3. **Ordinary Wake Minimality & Memory Index Separation (`tree_object.py`)**:
   - Kept `V2_T_MIN_NODES` minimal 4 context slices (`local_field`, `host_metrics`, `dynamics`, `world_overview`) with zero whole-tree or ledger dumps on ordinary wakes.
   - Removed `recent_records` body leaks from `world_overview.memory`, exposing pure index metadata `record_index` (`key` + optional `tags`, never `value`).

4. **Windows >4KB Async Stdin Fix & Objective Protocol Calibration (`codex_backend.py`)**:
   - Moved `proc.stdin.write` into a concurrent daemon thread in `CodexSubscriptionBackend._run_subprocess`, preventing Windows 4KB pipe deadlocks and preserving immediate cancellation/timeout enforcement.
   - Added stateless `mode="blank_json"` support in `CodexSubscriptionBackend` and `StructuredChatModelBackend` for blank-model counterexample fallback.
   - Calibrated `NEUTRAL_PROTOCOL_PROMPT` with accurate `/Agent/行为树` signatures (`回滚提交: {"commit_ref"}`, `查节点`, `移动节点`), Format-8 `when`/`do` syntax, blackboard fact paths, `skill` relay fields, and objective `dynamics_flip` definition with zero behavioral nudges.

5. **Verification (`tests/test_world_phase_d3.py`, `tools/dev_check.py`)**:
   - Added `tests/test_world_phase_d3.py` covering D3-T1..T8 and registered `test_world_phase_d3` in `tools/dev_check.py`.
