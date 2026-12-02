---
app: patch
---
- Fold chained overlapping autonomous (`own`) and learning (`learn`) calendar bursts of 3 or more items even when instantaneous overlap stays within lane capacity, and account for cross-category overlaps when computing crowding so mixed `owner`/`own`/`learn` slots collapse cleanly into grouped cards instead of scattering into narrow pills.

---
- 修复日历视图中连续重叠的自主运行（`own`）和学习（`learn`）事件链在瞬时并发数未超列宽上限时不折叠的问题（`>= 3` 项直接折叠为分组卡片），并在计算拥挤度时计入同时间窗内其他分类的重叠事件，避免 `owner` / `own` / `learn` 混排时被挤成碎小胶囊。
