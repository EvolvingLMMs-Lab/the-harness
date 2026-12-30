---
agent: patch
---
Fix dead soft-leaf pruning to recognize `origin.time` alongside `origin.at` (taking `max(created, origin)` for leaf birth time) and immediately clear `leaf_first_seen` entries when leaves are pruned, deleted, or replaced so recreated same-name leaves are not prematurely pruned.
<!-- zh -->
修复死软叶剪枝未识别 `origin.time`（与 `origin.at` 一并作为出生时间证据，取 `max(created, origin)`）以及剪除、删除或替换节点后未立即清理 `leaf_first_seen` 导致同名重建叶子继承过期时间戳而被二次误剪的问题。
