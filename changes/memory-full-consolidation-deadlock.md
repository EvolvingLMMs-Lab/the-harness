---
agent: patch
---
Background learning now handles full memory stores without spamming main-chat error notices, runs consolidation in archive-before-write order with rollback safety across all memory scopes, and triggers idle consolidation when whole-store occupancy nears capacity.
<!-- zh -->
后台学习在记忆库满仓时不再向主会话连续报错，整理流程改为先归档释放空间再合并或拆分并支持失败回滚，同时在全库占用接近上限时自动触发空闲整理。
