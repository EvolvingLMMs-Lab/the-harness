---
agent: patch
---

Tighten Phase 1a Behavior Tree memory pointer semantics:

- Prevent archived higher-priority memory entries (e.g. archived `scoped:<key>`) from silently falling through to lower-priority active same-name entries (e.g. `global:<key>`) during `assemble_context()`, recording `archived_skips` instead.
- Standardize silent bare-key priority rebind receipts as `rebound_bt_refs: [{node, enabled, key, from_address, to_address}]` on both `remember()` write-hijack and `forget()` / `delete_memory_file()` delete-fallthrough, and include `from_address`/`to_address` on atomic `move` `rewritten_bt_nodes` receipts.
- Export `HOT_OVERFLOW_NOTICE_MAX` alias and expand Phase 1a acceptance coverage for 25+ evicted hot entries, archive-no-fallthrough, and full-text-only promote deduplication (never dropping BT injection for hot entries folded into `more` stubs).

<!-- zh -->

收紧 Phase 1a 行为树记忆指针语义：

- 禁止高优先级已归档条目（如归档的 `scoped:<key>`）在 `assemble_context()` 期间静默穿透到低优先级同名活跃条目（如 `global:<key>`），统一跳过并记入 `archived_skips`。
- 在 `remember()` 写入劫持与 `forget()` / `delete_memory_file()` 删除回落中统一输出 `rebound_bt_refs: [{node, enabled, key, from_address, to_address}]` 回执，并在原子 `move` 的 `rewritten_bt_nodes` 中同步提供 `from_address`/`to_address` 字段。
- 导出 `HOT_OVERFLOW_NOTICE_MAX` 别名，并补齐 25+ 溢出热区上限、归档禁穿透与仅按全文热区去重（绝不丢弃折为 `more` 存根条目的 BT 注入）回归测试。
