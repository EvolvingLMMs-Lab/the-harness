---
app: patch
---

Align the desktop composer model resolution with the backend three-tier hierarchy (`chat override -> identity default -> global default`) by preserving `model` on `app.identity` and resolving `defaultEntry(app)` / `current(app)` through shared `models.resolveDefaultEntry()` and `models.resolveChatModel()`, so new/draft chats under an identity with its own default model display and use that identity's default instead of the global default.

<!-- zh -->

对齐桌面端输入框模型解析与后端三层回退规则（`对话单独覆写 -> 当前身份默认模型 -> 全局默认模型`）：在 `app.identity` 上保留身份默认模型并在 `composer.js` 经由 `models.resolveDefaultEntry()` / `models.resolveChatModel()` 解析，修复在配置了专属默认模型的身份下新建对话时输入框错误显示全局默认模型的问题。
