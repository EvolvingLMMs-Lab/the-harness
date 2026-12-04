---
core: minor
agent: minor
app: minor
---
Approvals now use opaque machine IDs (`apr_<hex>`) instead of sequential `A1`–`A99` codes across the host, GUI, TUI, and desktop notifications, keeping short codes strictly isolated to text-only external channels. Approval cards also localize built-in reasons, hide "Allow for this session" on credential/login requests, and avoid repeating the current chat title. Commons messages now use opaque 16-char hex IDs and support structured `reply_to` / `reply_preview` quotes with native reply UI in GUI and TUI.

<!-- zh -->
审批请求全链路改用不透明机器 ID（`apr_<hex>`），不再在桌面通知、GUI 审批卡片、审批条、收件箱和 TUI 中暴露 `A1`–`A99` 短码，短码仅保留给纯文本外部频道使用；同时本地化内置审批原因、在凭证/登录类审批上隐藏“本会话允许”按钮并去掉当前会话标题重复。Commons 消息改用 16 位不透明十六进制 ID，并新增结构化 `reply_to` / `reply_preview` 回复引用协议及 GUI/TUI 原生回复交互。
