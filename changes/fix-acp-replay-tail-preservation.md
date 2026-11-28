---
external-agents: patch
---
Persist ACP model session handles and resume them across restarts, hibernation, and cache eviction using standard ACP v1 `session/resume` (falling back to `session/load`), preserving server-side context and prompt cache instead of replaying full histories into `session/new`. When an agent cannot resume/load a session, cap `session/new` replays to a safe format-agnostic character budget preserving the initial context and latest turns.
<!-- zh -->
按 ACP v1 标准协议实现 `AcpModel` 会话持久化与跨进程恢复：重启、休眠或缓存换出后优先通过 `session/resume`（回退 `session/load`）直接接回原 ACP 会话，完整保留上下文与 prompt cache，不再把超长历史整段重放进 `session/new` 触发下游截尾；对于不支持恢复的后端则保留格式无关的保尾安全上限。
