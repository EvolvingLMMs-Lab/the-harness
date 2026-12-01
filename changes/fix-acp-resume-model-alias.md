---
core: patch
external-agents: patch
---
Resuming a hibernated ACP conversation (such as Claude Code) no longer fails when the adapter reports a family alias on `session/resume` instead of the concrete versioned model ID returned on `session/new`.
<!-- zh -->
恢复休眠的 ACP 会话（例如 Claude Code）时，若适配器在 `session/resume` 返回的是模型族别名而非 `session/new` 时的具体版本号 ID，不再报模型不存在错误。
