---
agent: minor
external-agents: minor
---
Expose real reported context fill ratios alongside `context_fill_source` (`reported` vs `estimated`) on the Behavior Tree Blackboard, and emit internal `session.model_changed` and `session.compacted` lifecycle events (including inferred silent ACP compaction drops).
<!-- zh -->
将真实上报的上下文水位比例与来源 `context_fill_source`（`reported` / `estimated`）接入行为树黑板，并新增 `session.model_changed` 与 `session.compacted` 内部生命周期事件（覆盖显式压缩及 ACP 静默自压缩骤降反推）。
