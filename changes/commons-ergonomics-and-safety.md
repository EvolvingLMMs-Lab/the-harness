---
core: patch
agent: minor
external-agents: patch
---
Shared Commons rooms now enforce uniform tool boundaries across all model backends, target reactions accurately by sequence number, respect muted (`off`) room policies before waking, sync cross-window self-posts passively into the room context, check room freshness before sending to prevent duplicate or stale replies, allow shared memories to graduate out of local trusted Commons while keeping external group chats isolated, skip bystander wakes on peer-to-peer `@mention` sidebars, and reliably run quiet review after new windows finish.
<!-- zh -->
公共空间房间现在在所有模型底座下统一收口工具权限边界，按序号精准贴反应，在静音（`off`）策略下直接截断唤醒，把跨窗口发进房间的消息被动同步进房间上下文，发消息前自动校验是否有新消息到达以防撞车与过时回复，将本机自养公共空间与外部陌生群聊的记忆权限分层，对点名他人的旁观消息零成本静默并在后续被点名时自动补齐上下文，同时修复新窗口结束后自动复盘漏跑的问题。
