---
agent: patch
app: patch
---
Preserve earlier messages and artifacts in long multi-step conversations instead of truncating them at 500/800 raw events, and strip heavy internal model-call blobs from UI chat fetches.
<!-- zh -->
修复长任务产生大量步骤事件后，前面历史对话与产物卡片因 500/800 条固定截断窗口而消失的问题，并在界面拉取时自动裁剪冗余的模型内部请求/响应大体积字段。
