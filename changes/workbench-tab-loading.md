---
app: patch
---
Avoid redundant loading spinners and stalled requests in the workbench side panel: render cached overview, file tree, changes, and local tabs immediately on tab open/switch with background refresh, surface retryable errors if file/artifact fetches fail or views throw, and pause inactive terminal SSE streams so switching chats does not exhaust the browser's HTTP/1.1 connection pool.

<!-- zh -->
修复右侧工作区面板频繁或持续卡在“正在加载…”的问题：切换已打开标签页或新建标签页时优先使用已缓存/本地状态立即渲染并在后台静默刷新；文件或产物文档加载失败及视图异常时改为展示可重试错误卡片；切换对话或收起底部终端时自动暂停非当前对话的终端 SSE 流并在切回时按序号续接，避免耗尽浏览器 HTTP/1.1 同源连接池。
