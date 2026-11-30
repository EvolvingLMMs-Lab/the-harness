---
core: patch
agent: patch
app: patch
---

Expose `budget_available` as a single source of truth from the backend for ACP identities (`acp:*`) and consume it consistently across desktop GUI, terminal TUI, and CLI: hide dollar cost/budget metadata in optional summaries (Ghost Bot switchers, status bars, calendar sidebar, identity creation/onboarding, and delete confirmations) and display "Unavailable" in dedicated usage and daily-limit views instead of misleading `$0.00` figures or non-functional budget inputs.

<!-- zh -->

由后端统一计算并下发 ACP 身份（`acp:*`）的 `budget_available` 能力标识，并在桌面端 GUI、终端 TUI 与 CLI 保持一致：在 Ghost Bot 切换器、状态栏、日历侧栏、新建/引导弹窗及删除确认等非必要位置隐藏费用与额度信息，在「设置 › 用量」「设置 › 额度与自主」以及 `/usage`、`harness usage` 等专属视图中显示「不可用」，避免误导性的 `$0.00` 与无效美元额度输入。
