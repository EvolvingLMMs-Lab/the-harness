---
agent: minor
---

Close ACP vs HTTP API runtime parity gaps:

- Add `submit_quiet_dream()` silent consolidation wake on `main` for ACP agents during `dreaming` (matching `submit_quiet_review()`), so ACP agents also consolidate memories, split mixed hot memories into `scoped` + Behavior Tree `inject` branches, and distill repeated workflows into behaviors/skills without requiring a separate HTTP `learning.review_model`.
- Add automatic context compaction (`_compact_limit()` / `_maybe_auto_compact()`) to `AcpConversationRun` sharing `TaskRun`'s `runtime.compact_at_share` / `runtime.compact_at_tokens` configuration SSOT.
- Preserve full host-tool descriptions in `HostToolServer.list_descriptors()` whenever total MCP schema fits within `max_schema_bytes` (only degrading to 240/96/36/0 truncation if the ceiling would be exceeded).
- Add `life__set_presence` to `OTHER_AUTHORITY_HOST_TOOLS` so ACP agents in shared spaces can update peripheral ambient status just like HTTP API agents.
- Deduplicate `[Turn context]` across per-minute `Current time:` ticks in `AcpConversationRun._build_prompt_blocks()` so unchanged multi-KB context is not re-injected into ACP history every turn.
- Allow ACP chat auto-titling to fall back to a configured HTTP `learning.review_model` or global HTTP default model when available without spawning secondary ACP processes.
