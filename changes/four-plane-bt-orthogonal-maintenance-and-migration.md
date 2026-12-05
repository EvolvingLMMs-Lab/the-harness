---
agent: minor
---
Agents now organize their Behavior Tree into four explicit planes (`safety`, `context_assembly`, `dispatch`, and `self_maintenance`) with four orthogonal builtin maintenance skills (`builtin.compact_context`, `builtin.curate_experience`, `builtin.update_memory`, `builtin.evolve_tree`), L4 same-tick arbitration, monotonic epoch CAS, dual private/shared exposure gates, and lossless legacy upgrade and rollback via `the-harness agent doctor` and `the-harness agent upgrade`.
<!-- zh -->
Agent 行为树现已重构为四平面结构（`safety`、`context_assembly`、`dispatch`、`self_maintenance`），引入四个正交内置维护技能（`builtin.compact_context`、`builtin.curate_experience`、`builtin.update_memory`、`builtin.evolve_tree`）、L4 同拍优先级仲裁、单调 epoch CAS、私聊/共享房间双正交隐私暴露闸，以及通过 `the-harness agent doctor` 与 `the-harness agent upgrade` 实现的旧 Agent 无损升级与逐字节回滚。
