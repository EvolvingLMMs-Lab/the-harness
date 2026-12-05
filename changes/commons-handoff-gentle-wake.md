---
agent: minor
---
Local-Commons room-to-personal handoffs (`life__intend(op="add")`) now trigger a rate-limited (90s cooldown), Behavior-Tree-governed gentle wake of `main` on own budget and return a self-proving 3-state `wake_status` receipt (`woken`, `cooldown`, or `passive_next_turn` with objective `wake_reason`), preserving untrusted peer provenance and keeping external shared rooms strictly passive.
<!-- zh -->
本地 Commons 共享房间向个人空间交接（`life__intend(op="add")`）现通过标准行为树按 90 秒冷却限频温和唤醒 `main`（仅使用自主预算），并返回自证三态回执 `wake_status`（`woken`、`cooldown` 或附带客观 `wake_reason` 的 `passive_next_turn`），同时保留不可信对等来源标记并保持外部共享房间严格被动。
