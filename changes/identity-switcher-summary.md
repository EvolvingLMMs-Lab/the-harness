---
core: patch
agent: patch
app: patch
---

Unify Ghost Bot switcher subtitles across all identities (showing connected places count and today's spend consistently for active and inactive identities in the desktop sidebar, settings picker, and TUI pickers) and resolve `agent.model` SHA-256 entry IDs into human-readable `model_name` labels so raw model hashes are never displayed.

<!-- zh -->

统一 Ghost Bot 切换列表（桌面端侧栏、设置页切换器及 TUI 身份选择器）中所有身份的副标题格式，为当前和非当前身份一致展示连接的环境数与今日花费；同时将 `agent.model` 的内部 SHA-256 条目 ID 解析为可读的模型名称（`model_name`），避免界面暴露原始哈希字符串。
