---
agent: patch
---
Stabilize `FeedWatch` HTML webpage fallback (`source_type == "html"`) against false-positive `feed.new_item` drift on dynamic `<div>`-heavy sites: exclude hidden/non-snippet subtrees (`hidden`, `aria-hidden="true"`, `inert`, `data-nosnippet`) and nested chrome/sponsor/ad/cookie/hiring/ARIA-landmark containers inside `<main>` with void-safe stack tracking, and compute `page-<digest>` from the visible title + summary window normalized for volatile relative-age timestamps and live viewer counters without altering the human-readable `summary`.
<!-- zh -->
消除 `FeedWatch` 网页回退快照（`source_type == "html"`）在动态 `<div>` 站点上的摘要漂移误报：通过兼容 HTML5 空元素的嵌套栈追踪过滤 `<main>` 内的隐藏节点（`hidden`、`aria-hidden="true"`、`inert`、`data-nosnippet`）以及赞助/招聘/Cookie/ARIA 地标等外围容器，并在保持人类可读 `summary` 原文不变的前提下，仅基于可见标题与摘要窗口对相对时间与实时在线/浏览计数做归一化指纹计算。
