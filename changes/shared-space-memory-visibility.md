---
agent: minor
app: minor
---
Memories now carry an explicit visibility setting (`shared` by default, or `private` to keep confidential entries blocked in multi-participant spaces) so agents retain their identity, shared memories, and Behavior Tree context in Commons and group rooms without leaking private entries. Cross-chat history search is now recency-first and tokenized, and warm shared-room sessions properly sync authority and expose history lookup when the owner addresses the agent.
<!-- zh -->
记忆新增可见性设置（默认 `shared` 共享，显式标记 `private` 的条目在多人空间由 L4 硬拦截），让 Agent 在 Commons 和共享房间中保持完整记忆与行为树上下文，同时继续严格隔离私密信息。跨对话历史搜索改为按时间倒序与分词匹配，并修复共享房间暖会话在主人点名时的权限同步与历史检索能力。
