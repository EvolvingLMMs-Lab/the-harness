---
agent: patch
app: patch
---
Fix a race window between turn settlement and desktop self-update idle restarts where `life-state.json` could still retain a `started` job after leaving `busy`, preventing spurious `interrupted by unexpected shutdown` wakes after self-update restarts.
<!-- zh -->
修复回合收尾与桌面自更新空闲重启之间的竞态窗口：在离开 `busy` 之前先将已完成任务从队列持久化状态中清除，并让更新空闲检测同时涵盖 `settling`、`current` 与已启动队列任务，避免自更新重启后产生误报的 `interrupted by unexpected shutdown` 唤醒。
