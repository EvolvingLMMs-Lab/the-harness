---
core: patch
agent: patch
---
Keep first-person autonomous thought continuations cleanly separated from owner messages: models without native assistant prefill receive `[HH:MM | self]` with `<inner_thought>...</inner_thought>` (preventing role confusion where models mistake self-thought for user speech), while models with `supports_prefill = true` place the stem exclusively in the trailing assistant channel without duplicating it into `role: "user"`.
<!-- zh -->
修复自主续思在非 prefill 模型（如 DeepSeek）上被误当成用户输入的问题：保留第一人称自驱起手，不支持尾置 `assistant` prefill 的模型改为使用 `[HH:MM | self]` 与 `<inner_thought>...</inner_thought>` 明确区分「自己」与 `[HH:MM | owner]`；开启 `supports_prefill` 的模型则仅在末尾 `assistant` 角色中注入，不再重复写入 `user` 消息。
