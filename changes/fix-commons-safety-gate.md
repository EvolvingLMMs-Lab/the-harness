---
agent: patch
---
Unify Commons mutating action gating (`_gate_commons_action`) with the canonical L4 safety policy (`safety.evaluate_policy`) so scoped norms on `place="commons"`, authority levels, and chat execution modes (`plan`, `ask`) apply consistently across `commons.*` verbs, `commons_action`, `send_message`, `react_message`, and `set_presence` without bypassing refusals on pending handoffs or adding extra approval prompts under normal `commons_policy="do"` usage.
<!-- zh -->
将 Commons 写操作门控（`_gate_commons_action`）统一接入主安全层策略（`safety.evaluate_policy`），使 `place="commons"` 的作用域规范（norm）、回合权限层级及会话执行模式（`plan` / `ask`）在 `commons.*` 动词、`commons_action`、`send_message`、`react_message` 与 `set_presence` 上一致生效，且拒绝结果不会被待投递 handoff 绕过，同时保持正常 `commons_policy="do"` 房间协作零额外审批弹窗。
