---
external-agents: patch
---
Pin `ANTHROPIC_MODEL` on Claude Code ACP launches when an explicit non-default model is configured, preventing a global `~/.claude/settings.json` default from forcing transient `/model` ping-pong switches on idle-hibernate `session/resume`, and isolate pooled Claude peers by explicit model.
<!-- zh -->
在为 Claude Code ACP 配置了显式非默认模型时注入 `ANTHROPIC_MODEL` 环境变量并按显式模型隔离共享 peer，避免空闲休眠恢复（`session/resume`）时被全局 `~/.claude/settings.json` 默认模型触发来回 `/model` 切换噪音。
