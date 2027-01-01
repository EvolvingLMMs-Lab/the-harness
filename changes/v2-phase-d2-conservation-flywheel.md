---
agent: minor
---

Implement Phase D2 global KKT conservation flywheel, transparent blackboard `modulated` competition, passive/proactive decoupling, and causal precursor reinforcement:
- Decouple `V2_T_MIN_NODES` under `dispatch` into pure passive `wake_on_local_field`, `proactive_dispatch` (`selector`, `selection="modulated"`), and default proactive leaf `wake_on_proactive_flip` (plus `idle_noop`), and export `V2_DEFAULT_INJECT_NODE_NAMES` in `packages/agent/harness_agent/tree/tree_git.py`.
- Wire `Tree._tick_v2` in `packages/agent/harness_agent/tree/reactions.py` to rank `selection="modulated"` selectors directly from transparent blackboard `facts["dynamics"]["nodes"][name]["gate_drive"]` (with event-specificity and silence-absorber priority, plus transparent `gate_open`/`refractory_ok` gating) with zero coupling to internal `Tree.dynamics` / `dispatcher`, leaving legacy traversal untouched.
- Isolate redundant backoff (`_node_redundant_streak` / `_node_waste_pressure`) per node in `CognitiveDynamicsPolicy` (`packages/agent/harness_agent/world/adaptation_policy.py`) while keeping global KKT conservation (`lambda`, `lambda_cap`, `mu`, `gamma`, `cost`) shared across the Agent, and add optional `record_wake_usage` to feed multi-step model call load, duration, and cost back into KKT homeostasis.
- Track effective `skill` and non-empty `inject` nodes per tick in `tree_object.py` and reinforce effective `skill` + non-default custom `inject` causal precursors on `effective=True` wakes in `agent_objects.py` (excluding `V2_DEFAULT_INJECT_NODE_NAMES`, failing nodes, and collateral penalties on redundant wakes) while invoking `record_wake_usage` optionally for clause 9.5 zero-change plugin replaceability.
- Add `tests/test_world_phase_d2.py` (D2-T1..T7), register it in `tools/dev_check.py`, and align the two affected seed-tree assertions in `tests/test_world_layer4.py` and `tests/test_world_layer5.py`.
