---
core: patch
agent: patch
external-agents: patch
app: patch
---

Separate current context window occupancy (`context_tokens`, sourced from ACP `usage_update.used`) from cumulative multi-step turn billing tokens (`input_tokens`) across ACP runners, agent state, desktop GUI, overview, and TUI.

- Track, persist, and stream ACP `usage_update.used` / `size` in `AcpConversationRun` and `AcpModel` (including `session/load` replay, mid-turn updates, and compaction resets) while marking multi-step `model_reply` records so billing totals are never misread as window occupancy.
- Render external ACP context inspectors with real window occupancy and free space plus expandable Harness-injected details (without fabricating native prompt categories), and self-heal legacy persisted sessions whose recorded `input_tokens` exceeded the model window.

<!-- zh -->

将「当前上下文窗口实际占用（`context_tokens`，取自 ACP `usage_update.used`）」与「多步轮次累计计费 token（`input_tokens`）」在 ACP 运行器、Agent 状态、桌面端 GUI、概览与 TUI 中彻底分离。

- 在 `AcpConversationRun` 与 `AcpModel` 中完整接收、持久化并实时推送 ACP `usage_update.used` / `size`（覆盖 `session/load` 回放、轮内更新及压缩重置），并标记多步 `model_reply`，避免整轮累计消耗被误当成窗口占用（如 1393 万 / 105 万、1327.7%）。
- 外部 ACP 对话的上下文弹窗仅展示真实的已用空间与可用空间及可展开的 Harness 注入项（不再套用原生循环的硬编码系统提示词/工具估算），同时对磁盘上已写入超窗旧值的历史会话自动自愈降级。
