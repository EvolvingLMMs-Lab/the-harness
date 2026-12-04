---
agent: patch
---
Behavior Tree trace replay and dry-run preview now record privacy-safe owner turns and compact fact snapshots, evaluate missing facts with Kleene 3-valued logic (`undetermined_count` and `missing_facts`), and separate failed wake turns and time-gap-broken streaks from genuine idle no-ops.
<!-- zh -->
行为树历史重放与预演现在会以无正文泄漏的方式记录主人直发消息与紧凑事实快照，对缺失事实使用 Kleene 三值逻辑（汇报 `undetermined_count` 与 `missing_facts`），并将报错轮次及跨时间空档断段从真实空闲空转中单列区分。
