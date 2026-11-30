---
core: minor
agent: minor
app: minor
external-agents: patch
---
Approval prompts now use a single structured human-readable format across the desktop app, terminal chat, notifications, and channels, with technical arguments collapsed under Details; ACP turns automatically exempt internal `harness-host` bridge calls (such as `end_turn_silent`) and route external tool permissions through the safety layer, while consecutive quiet background events fold into one expandable summary line.
<!-- zh -->
批准卡片现已在桌面端、终端对话、系统通知与渠道消息中统一使用人类可读的结构化文案，并将技术参数折叠在「详情」中；ACP 会话会自动放行宿主内部 `harness-host` 桥接调用（如 `end_turn_silent`）并统一经由安全层裁决外部工具权限，同时将连续的静默后台事件折叠为单行可展开摘要。
