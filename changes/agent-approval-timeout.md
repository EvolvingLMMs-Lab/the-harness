---
external-agents: patch
---
An approval request of an agent that works on its own (Claude Code, Codex and other ACP agents) is cancelled after `approvals.timeout_minutes`. It was always cancelled after two minutes, whatever the setting; with the default `0` it now waits as long as it takes.
<!-- zh -->
自己干活的 agent（Claude Code、Codex 和其他 ACP agent）的批准请求现在按 `approvals.timeout_minutes` 取消。以前不管怎么设置都是两分钟后取消；默认值 `0` 现在表示一直等。
