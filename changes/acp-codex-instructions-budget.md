---
core: patch
external-agents: patch
---
Align `instructions.py`'s default `max_bytes` with `settings.py` (65,536 bytes), bridge `instructions.max_bytes` into Codex ACP's `project_doc_max_bytes` without downgrading higher user settings, and advertise ACP `session.notices` so adapter warnings stay in structured trace records instead of assistant reply bubbles.
<!-- zh -->
对齐 `instructions.py` 与 `settings.py` 的默认 `max_bytes`（65,536 字节），在启动 Codex ACP 时桥接 `instructions.max_bytes` 到 `project_doc_max_bytes`（不降级更高的用户配置），并声明 ACP `session.notices` 能力以将适配器告警收进结构化 trace 记录，不再混入助手回复气泡。
