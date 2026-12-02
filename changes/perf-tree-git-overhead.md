---
agent: patch
---
Reduce Git subprocess overhead in the Format 8 Behavior Tree engine by reading `.git/` refs directly via stdlib (0 subprocesses for `current_branch`, `head_sha`, `branches`), memoizing `log`/`status` by exact `(HEAD, stat-fingerprint)`, caching the packed seed repository across processes by content hash, staging only touched node paths in `commit_all`, and adding an atomic `Tree.batch()` context manager.
<!-- zh -->
优化 Format 8 行为树原生 Git 后端的子进程开销：通过 Python 标准库直接读取 `.git/` 引用（`current_branch`、`head_sha`、`branches` 零子进程），按精确 `(HEAD, stat 指纹)` 缓存 `log`/`status`，按内容哈希跨进程复用已打包的种子仓库，提交时仅暂存改动节点文件，并新增原子批提交上下文 `Tree.batch()`。
