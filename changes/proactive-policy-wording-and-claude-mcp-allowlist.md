---
agent: patch
external-agents: patch
---
Clarify in agent context that a place's proactive policy (`off`/`learn`/`do`) applies only to autonomous self-initiated turns while owner-directed turns can always write, and pre-allow Harness's loopback `harness-host` MCP tools in Claude Code ACP sessions so its permission classifier does not reject host tools such as `life__place_policy` before Harness's own approval flow runs.
<!-- zh -->
在 agent 上下文中明确目录的主动策略（`off`/`learn`/`do`）仅限制自主唤醒轮次、主人直接下达的修改始终可写，并在 Claude Code ACP 会话中预放行 Harness 本机回环 `harness-host` MCP 工具，避免其权限分类器在到达 Harness 审批前误拒 `life__place_policy` 等宿主工具。
