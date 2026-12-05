---
agent: patch
external-agents: patch
---
Propagate ACP v1 `config_option_update` and `session/resume` external model/effort changes to `session.model_changed` (with compaction-baseline reset and setup/duplicate suppression).
<!-- zh -->
接通 ACP v1 `config_option_update` 与 `session/resume` 外部模型/思考强度变更到内部 `session.model_changed` 事件（同步重置压缩基线，并屏蔽首次建会话与重复推送误报）。
