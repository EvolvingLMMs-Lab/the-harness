---
agent: patch
external-agents: patch
---
Fix autonomous wake stability: classify non-recoverable errors (`context_overflow`, `auth_error`, `config_error`) with `error_recoverable` in decision traces, attempt at most one emergency compaction before latching a persistent per-chat context-overflow halt with a single owner notification, decouple fault backoff resets from unrelated world events, persist and canonicalize `active_idle` cooldowns while routing all endogenous idle wakes strictly to private `main`, and charge ACP conversation turns into the spending account so `own_calls_1h` and `pace_ok` match API backends.
<!-- zh -->
修复自主唤醒稳定性问题：在决策追踪中区分不可恢复错误（`context_overflow`、`auth_error`、`config_error`）并记录 `error_recoverable`；上下文超限时最多触发一次紧急压缩并重试，仍超限则持久化锁停该会话的自主唤醒并仅通知主人一次；将故障退避重置与无关外部事件解耦；持久化并规范化 `active_idle` 冷却并强制所有内生空闲唤醒仅路由至私密主会话 `main`；为 ACP 会话补齐花费账本记账，使 `own_calls_1h` 与 `pace_ok` 在 API 与 ACP 后端保持一致。
