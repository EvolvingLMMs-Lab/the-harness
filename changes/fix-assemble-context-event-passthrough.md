---
agent: patch
---
Pass the active turn's triggering event(s) into `Life.assemble_context` so Behavior Tree `inject` nodes conditioned on events (such as `intention.due`, `session.model_changed`, `session.compacted`, and `resumed_after_restart`) match and mount context reliably without duplicate injection or cross-chat leakage.
<!-- zh -->
修复 `Life.assemble_context` 拼装上下文时未传入当轮触发事件的缺陷，使依赖事件条件（如 `intention.due`、`session.model_changed`、`session.compacted`、`resumed_after_restart`）的行为树 `inject` 节点能够准确命中并注入上下文，同时保证多事件批次去重与跨会话 L4 隔离。
