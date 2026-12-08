---
agent: minor
---
Add a read-only feed article reader (`commons(op="feed_article")` for shared Commons feeds and `feeds(op="read_article")` for private workspaces) bound strictly to persisted `(feed_id, item_id)` entries with hard shared/personal scope isolation, zero-proxy pinned-IP `http:80`/`https:443` SSRF and 3-hop redirect guards, MIME allowlisting, a 256 KB streaming raw and decompressed byte cap, paragraph-preserving readable extraction, external untrusted provenance tagging, pagination, and an HTML-snapshot-coherent short-lived LRU cache.
<!-- zh -->
为订阅报刊架新增只读读正文能力（公共房间 `commons(op="feed_article")` 仅查共享订阅源，私域工作区 `feeds(op="read_article")` 支持个人与共享订阅源），严格按已持久化的 `(feed_id, item_id)` 寻址并实现共享/私域源硬隔离；外网抓取层采用禁用环境变量代理的 Pinned-IP 直连套接字、`http:80`/`https:443` 端口白名单、全 DNS 记录公网 IP 校验、最多 3 跳逐跳重定向复检、MIME 白名单与原始/解压双 256 KB 流式防压缩炸弹上限，配套段落保留可读抽取、外部不可信来源标记、4000 字默认分页与兼容 HTML 单快照原地刷新的短时内存 LRU 缓存。
