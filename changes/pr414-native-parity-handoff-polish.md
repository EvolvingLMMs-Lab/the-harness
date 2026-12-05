---
core: patch
agent: patch
external-agents: patch
---
Fixes Native API (`TaskRun`) personal action ledger parity on both write and injection paths, adds cross-turn and cross-restart `handoff_id` reconciliation with `completed_handoffs` room receipts, and splits trigger provenance into explicit `trigger_initiator` and `trigger_channel_trust` fields across both `intention.due` and `commons.send` handoff paths.
<!-- zh -->
修复原生 API（`TaskRun`）个人行动账本在写入侧与注入侧的对等问题，补齐跨轮与重启后的显式 `handoff_id` 核销及房间发言 `completed_handoffs` 回执，并在 `intention.due` 与 `commons.send` 双路径上将触发来源统一拆分为 `trigger_initiator` 与 `trigger_channel_trust`。
