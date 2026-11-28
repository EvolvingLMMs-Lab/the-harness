---
core: patch
agent: patch
app: patch
---
Eliminate startup delay on the Overview floating card by caching local and non-blocking SSH git status, skipping full context scans during overview reads, warming login-item status on host startup, and rendering cached or skeleton overview content immediately without redundant startup fetches.
<!-- zh -->
通过缓存本地及非阻塞 SSH Git 状态、概览读取时跳过完整上下文扫描、宿主启动时预热开机自启状态，以及在前端立即展示缓存或骨架概览并去除重复启动请求，消除 Overview 悬浮卡片的启动延迟。
