---
agent: minor
---
Remove hardcoded wall-clock cron nodes (`midnight_reset`, `morning_brief`, and fixed `00:30` `dreaming`) from the initial behavior tree (`T_0`, now 21 nodes, format 3). Budget replenishment is now a symmetric accounting-layer invariant that wakes deferred work immediately whenever budget refills or is raised; experience consolidation (`dreaming`) triggers on unconsolidated experience pressure while idle (`owner_active == false`); digests are produced on demand, during consolidation, or via explicit Calendar entries.
<!-- zh -->
从最小初始行为树 `T_0` 中移除硬编码墙钟定时节点（`midnight_reset`、`morning_brief` 与固定 `00:30` 的 `dreaming`），收敛为 21 节点零定时行为树（format 3）。预算恢复下沉为账本层对称不变量（跨日或主人调高预算均即时苏醒并释放延后事件）；经验整合改为“未整合压力 + 空闲窗口（`owner_active == false`）”状态驱动；汇总报告改为按需生成、整合时记录或由主人通过日历显式订阅。
