---
core: minor
agent: minor
app: minor
---
Calendar week view now uses Google Calendar-style cascading overlap for concurrent cards and folds dense bursts strictly within each category (`Scheduled`, `Autonomous`, `Learning`) with matching colors instead of undifferentiated grey blocks; Behavior Tree reactions and silent no-op wakes no longer clutter the calendar, and `Paused / Asleep` now renders live and completed pause/sleep bands across GUI, TUI, and CLI.
<!-- zh -->
日历周视图现采用类似 Google Calendar 的阶梯层叠布局解决窄列重叠遮挡，并按左侧分类（计划任务、自主运行、学习）分色折叠密集事件；行为树触发与静默空转唤醒不再写入日历，同时「暂停 / 休眠」层在桌面端、TUI 与 CLI 中实时展示进行中与历史暂停/休眠时段。
