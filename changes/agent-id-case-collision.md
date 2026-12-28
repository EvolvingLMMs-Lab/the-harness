---
agent: patch
---
Creating an identity whose ID differs from an existing one only in case (`IRIS` beside `iris`) is refused and leaves the existing identity as it is. On a disk that ignores case it used to delete that identity and its world. A creation that fails removes only what it made itself.
<!-- zh -->
新建身份的 ID 与已有身份只差大小写（已有 `iris` 时新建 `IRIS`）现在会被拒绝，已有身份保持原样。以前在不区分大小写的磁盘上，这会删掉那个身份和它的世界。创建失败时只删除这次创建自己写下的内容。
