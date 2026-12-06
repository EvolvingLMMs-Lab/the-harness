---
agent: minor
---

Phase 1b of the Unbounded Blackboard + Hot Register + Behavior Tree Pointer memory architecture:

- Add atomic metadata index `memory/.index.json` (keyed by filename, never bare key, with `memory/*.md` remaining SSOT) updated incrementally inside `.memory.lock` on every memory mutation (`remember`, `move_memory`, `archive_memory`, `restore_memory`, `promote_proposed_memory`, `restore_memory_entry`, `save_memory_file`, `delete_memory_file`, `rebuild_memory_index`), with one-shot self-heal on missing/corrupt index or startup drift and single-stat exact-file disk fallback before declaring missing/dangling refs.
- Switch `assemble_context()`, `memory_context()`, `memory_entry()`, and single-entry writes onto true `O(depth + k)` / `O(hot)` / `O(1)` indexed reads with zero scanning of unmounted `scoped` or `archive` `.md` files, and remove the `MEMORY_USE_MAX_ENTRIES = 4000` LRU truncation in `.usage.json` (pruning only records whose files no longer exist in active/archive memory).
- Complete arbitrary-cell read-head access on `life__recall` within the caller's L4 visibility boundary: add `O(1)` exact-key/canonical-address direct read (`recall(key=...)` / `op="get"`) and deterministic zero-`.md`-read paginated enumeration (`recall(op="list", scope=..., mounted=..., cursor=..., limit=...)`) where `total` strictly counts only entries visible in the current chat/place (`sealed_payload_read_probe().count == 0` in shared rooms).

<!-- zh -->

无界黑板 + 热区寄存器 + 行为树指针记忆架构 Phase 1b：

- 新增同锁原子元数据索引 `memory/.index.json`（按文件名建键防止跨作用域同名覆盖，`memory/*.md` 保持唯一事实源），在既有 `.memory.lock` 内随全部记忆写删移归档操作增量原子更新；支持缺失/损毁及启动漂移的一次性自愈，以及索引漏查时的单次 `stat` 精确回盘（避免将健康磁盘条目误报为悬空指针）。
- 将 `assemble_context()`、`memory_context()`、`memory_entry()` 与单条写入全面切换至 `O(depth + k)` / `O(hot)` / `O(1)` 索引直读，稳态零扫描未挂载 `scoped` 或归档 `.md` 文件；移除 `.usage.json` 的 `4,000` 条 LRU 截断（仅清理已从活跃与归档移除的失效文件记录）。
- 在当前场所 L4 可见性边界内补齐 `life__recall` 任意格读写头完备性：新增 `O(1)` 精确 key / 规范地址直读（`recall(key=...)` / `op="get"`）与零 `.md` 读取的确定性分页全量枚举（`recall(op="list", ...)`），共享房间内 `total` 严格仅统计可见条目数且保持 `sealed_payload_read_probe().count == 0`。
