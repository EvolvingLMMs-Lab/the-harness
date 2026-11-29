---
app: minor
---

Redesigned the web app Timeline into an interactive four-layer Trajectory panel docked in the right Split Work Pane. It now folds `task_step` tool executions, model calls with token usage, reactions, checkpoints, interrupts, and `/api/lanes` child spans; supports idle-compressed active duration, equal-width sequence, and wall-clock modes with turn boundaries, brush-to-zoom, hover tooltips, search/error filtering, a turn-grouped step ledger, record inspector, and click-to-jump navigation into the chat transcript.

<!-- zh -->

将桌面/网页端的「时间线」重构为停靠在右侧工作面板中的交互式四层执行轨迹（Trajectory）视图。完整接入 `task_step` 工具调用、模型推理与 Token 用量、反应树触发、检查点、中断及 `/api/lanes` 子任务泳道；支持去空闲耗时 / 等宽序列 / 墙钟三种时间轴投影、轮次分界线、拖拽框选缩放、悬停指标提示、关键词与错误筛选、按轮次分组的步骤账本、详情检查器以及点击联动定位左侧对话。
