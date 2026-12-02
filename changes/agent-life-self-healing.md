---
core: minor
agent: minor
app: minor
---
The resident agent isolates per-identity startup failures, automatically quarantines corrupt runtime state or stale git locks on boot, surfaces the underlying startup error when its life is down, and supports one-click in-process recovery and Life-free agent diagnosis (`POST /api/host/recover`, `POST /api/agent/recover`, and **Diagnose & fix** in the sidebar).
<!-- zh -->
常驻 Agent 启动时按身份隔离异常，自动隔离损坏的运行时状态文件与残留 git 锁并重试，在服务未启动时直接展示真实失败原因，并支持在侧边栏一键原位恢复与无 Life 依赖的 Agent 自动诊断修复（`POST /api/host/recover`、`POST /api/agent/recover`）。
