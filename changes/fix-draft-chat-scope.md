---
app: patch
---

Prevent the frontend draft chat sentinel (`__draft__`) from leaking into backend workspace, rules, and update endpoints, and allow `/api/app/rules` and `/api/app/place_*` to resolve an explicit registered `place` when no persisted `chat` is provided.

<!-- zh -->

修复新建对话处于前端草稿态（`__draft__`）时切换到「自定义 → 规则 / 记忆」、输入框 `@` 补全或右侧工作区面板触发 `identity/session IDs` 校验失败的问题：前端不再向后端发送 `chat=__draft__`，改为透传草稿绑定的 `place`；后端 `/api/app/rules` 与 `/api/app/place_*` 在无 `chat` 时按已注册 `place` 解析项目上下文。
