---
app: patch
---
Fix stale Overview pull requests and git status by returning pending flags on stale-while-revalidate refreshes, supporting `refresh=1` cache bypass on `GET /api/app/overview`, and triggering forced Overview refreshes on manual refresh, turn completion, and window focus.
<!-- zh -->
修复概览面板拉取请求与 git 状态滞后的问题：后端缓存过期触发后台刷新时返回 `pending` 标记以通知前端回拉新数据，`GET /api/app/overview` 支持 `refresh=1` 强制跳过缓存，前端在手动刷新、对话轮次结束及窗口重新聚焦时自动触发强制刷新。
