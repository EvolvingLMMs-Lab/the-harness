---
app: patch
---
Render Commons and Showcase SVG previews as inert `<img>` data URIs instead of raw `innerHTML`, escape untrusted channel owner and calendar search text in DOM templates, and harden sandboxed HTML widget CSP injection against comment/tag decoys and bridge spoofing.
<!-- zh -->
将 Commons 与 Showcase 中的 SVG 预览改为安全的 `<img>` data URI 渲染以消除存储型 XSS，对频道绑定与日程搜索的 DOM 插值进行转义，并加固沙盒 HTML Widget 的 CSP 注入与 Bridge 防伪造机制。
