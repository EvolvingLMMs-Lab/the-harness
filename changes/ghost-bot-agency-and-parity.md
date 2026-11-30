---
core: minor
agent: minor
external-agents: patch
workspace: patch
---
Ghost Bot now uses Markdown-aware protocol parsing, unified static-system and append-only turn-context layering across API and ACP runners, a single live `Life` state SSOT (`life.state()` plus bound kernel `facts`/`reflexes()`), unified `end_turn_silent` / `<done>` silent turns, enriched objective world snapshots and skill attribution, and cross-frontend approval and quiet-background parity across Web, TUI, and CLI.
<!-- zh -->
Ghost Bot 现已具备 Markdown 边界感知的协议解析、API 与 ACP 双跑道统一的静态系统前缀与时间线增量上下文分层、统一的实时 `Life` 状态单一数据源（`life.state()` 及沙箱 `facts`/`reflexes()` 同步）、统一的 `end_turn_silent` / `<done>` 静默结束、更完整的客观世界快照与习得技能归因，以及 Web / TUI / CLI 三端一致的审批文案与静默后台折叠。
