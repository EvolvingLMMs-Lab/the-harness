---
core: patch
agent: patch
external-agents: patch
app: patch
---
Clicking Stop or pressing Esc immediately transitions the desktop app and terminal chat into a visible stopping state, escalates to Force stop after 3 seconds if teardown stalls, and cancels running kernels, ACP turns, and startup waits without waiting out grace windows.
<!-- zh -->
点击停止或按下 Esc 时，桌面端与终端会立即进入「正在停止…」状态（超过 3 秒未结束时自动升级为可点击的「强制停止」），并立即中断运行中的 kernel、ACP 回合与启动等待，不再干等 grace 超时或因外部 CLI 卡死而挂起。
