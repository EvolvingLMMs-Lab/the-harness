---
agent: patch
---
Scan shared work directories in a single `scandir` pass outside the world store lock using a single snapshot of `kept` metadata, eliminating redundant per-directory `realpath`, double `scandir`, and per-directory SQLite queries while avoiding world-lock stalls during directory traversal.
<!-- zh -->
共享工作目录的巡检改为在世界存储锁外，基于一次 `kept` 元数据快照执行单遍 `scandir` 扫描，消除逐目录重复 `realpath`、双遍 `scandir` 与逐目录 SQLite 查询，避免遍历目录期间长期占用世界锁阻塞并发读取。