---
agent: minor
---
Add universal departure-scoped suspension (`Life._departures` and `Job.data["wait_for_chat"]`) so explicit cross-place handoffs and step-overs suspend only the departed origin chat without a global lock, hold incoming origin events in history and `waiting[chat]` without early `experience` leakage or `_commons_seen_seq` advancement, show coarse L4-safe per-room `"外出中"` presence while away, enforce strict outbound/return ordering via `wait_for_chat`, unwind chained `A -> B -> C` departures step by step, support explicit `stay`/`background` opt-out on `intend`, and report background workers separately as `background_workers=N` in the room status pulse.
<!-- zh -->
新增通用离场挂起机制（`Life._departures` 与 `Job.data["wait_for_chat"]`）：显式跨场所交接/切换时仅挂起被离开的原会话（不做全局锁，无关场所照常并行）；离场期间原场所新消息照常落盘并暂存于 `waiting[chat]`，不唤醒、不推进 `_commons_seen_seq`、不提前写入跨场所 `experience`；离开 Commons 房间时仅在该房间在线成员行挂出 L4 安全的粗粒度「外出中」并在回屋时恢复；通过 `wait_for_chat` 门栓保证出门与回屋严格先后顺序；支持 `A -> B -> C` 逐级回退与 `intend` 的 `stay`/`background` 显式留原地选项，并在房间状态脉冲中将后台 `worker` / 隔离 worktree 子窗单独计为 `background_workers=N`。
