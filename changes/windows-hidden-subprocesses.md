---
core: patch
agent: patch
app: patch
browser: patch
computer: patch
eval: patch
external-agents: patch
github: patch
local-models: patch
workspace: patch
---
Background subprocesses on Windows now consistently pass `CREATE_NO_WINDOW` through a shared helper so the desktop app no longer flashes black console windows.
<!-- zh -->
Windows 上的后台子进程现在统一通过共享辅助函数传入 `CREATE_NO_WINDOW`，桌面端运行期间不再频繁弹出黑框命令行窗口。
