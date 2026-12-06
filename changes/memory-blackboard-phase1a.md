---
agent: minor
---

Phase 1a of the Unbounded Blackboard + Hot Register + Behavior Tree Pointer memory architecture:

- Remove the 64KB whole-store memory write wall (`MEMORY_CHARS`) across `Identity` write gates and maintenance consolidation so `scoped` Behavior Tree-addressable memory grows unbounded while preserving the per-entry 2,000-character limit (`ENTRY_CHARS`) and all L4 privacy/sealed boundaries.
- Fix `.state.json` `hot_chars` accounting to measure worst-case single-view prompt pressure instead of summing all chats/projects, make hot-memory overflow strictly oldest-updated evicted first with bounded non-silent `overflow_notice`/`evicted_keys`, and emit non-blocking `hot_budget_warning` on over-budget hot writes (never for `scoped`).
- Remove `store_memory_ratio >= 0.85` from default `dreaming` (with automatic migration of unmodified default trees) and pin `FACTS["store_memory_ratio"]` to `hot_memory_ratio` so legacy trees never loop on >64KB `scoped` blackboards.
- Add atomic `move_memory()` / `life__remember(op="move", ...)` inside `.memory.lock` preserving all entry metadata/L4 guards and atomically rewriting prefixed Behavior Tree pointers (`global:<k>`, `scoped:<k>`, `project:<place>:<k>`, `chat:<chat>:<k>`), plus bidirectional pointer lifecycle receipts (`dangling_bt_refs`, `archived_bt_refs`, `reattached_bt_refs`, `mounted_by_bt_nodes`, `shadowed_bt_refs`, `retargeted_bt_refs`), bare-key mount ambiguity rejection in `tree_evolve`, and hot-slice promote deduplication.
- Replace coarse `except Exception: pass` swallowing in context assembly with per-entry exception isolation and L4-safe visible failure markers (redacted to node name only in shared rooms).

<!-- zh -->

无界黑板 + 热区寄存器 + 行为树指针记忆架构 Phase 1a：

- 撤除全库 64KB 记忆写入总闸（`MEMORY_CHARS`），让 `scoped` 行为树可寻址黑板无界增长，同时保留单条 2,000 字符硬限（`ENTRY_CHARS`）及全部 L4 隐私/密封隔离边界。
- 修正 `.state.json` `hot_chars` 口径以真实反映单视图热区压力；热区溢出改为严格最久未改先出、带上限的非静默 `overflow_notice` / `evicted_keys` 提示，并在热区超预算写入时返回非阻塞 `hot_budget_warning`（绝不阻断或告警 `scoped` 写入）。
- 默认 `dreaming` 节点移除 `store_memory_ratio >= 0.85`（并自动迁移未修改的默认树），同时将 `FACTS["store_memory_ratio"]` 显式映射至 `hot_memory_ratio`，防止旧树在超过 64KB 的 `scoped` 黑板上空转。
- 在 `.memory.lock` 内新增原子 `move_memory()` / `life__remember(op="move", ...)`，逐字节保留全部元数据与 L4 守卫并在同锁内原子改写带前缀行为树指针；补齐双向指针全生命周期回执（`dangling_bt_refs`、`archived_bt_refs`、`reattached_bt_refs`、`mounted_by_bt_nodes`、`shadowed_bt_refs`、`retargeted_bt_refs`）、`tree_evolve` 裸 key 歧义拦截与热区升级去重。
- 拆除上下文组装中粗粒度 `except Exception: pass` 吞异常，改为逐条目隔离异常捕获并输出 L4 安全可见失败标牌（共享房间内仅暴露触发节点名，不泄露 key、错误正文或路径）。
