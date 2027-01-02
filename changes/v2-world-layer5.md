---
agent: minor
---

Implement Layer 5 pluggable generic transparent dynamics, exact zero-polling flip-clock proactivity, effective-vs-redundant Oracle wake homeostasis excluding automatic trace logging, and pure generic `wrap` self-rewriting with zero business special-case patches:
- Incrementally extend `harness_agent.tree.dynamics.CognitiveDynamics` with optional deterministic seeded initial perturbation, unified Layer 2 `sync_world_quota` (zero special-identity reserve), and read-only `node_snapshot` while preserving full backwards compatibility.
- Add exact one-shot timer scheduling and single-step timer jumps to `WorldClock` (`schedule_timer`, `cancel_timer`, `next_timer_at`, `list_timers`, `advance_to_next_timer`).
- Introduce replaceable `DynamicsPolicy` and `RecordRetentionPolicy` contracts (`world/adaptation_types.py`) and default plugin implementations (`world/adaptation_policy.py`), exposing all dynamics measurements transparently on `/Agent/黑板` for standard ordered BT evaluation.
- Wire objective execution tracing, automatic-log-excluded wake effectiveness feedback, anti-self-echo filtering, and zero-coupling plugin swapping into `AgentWorldRuntime` and `/Agent` handlers.
