---
core: patch
agent: patch
external-agents: patch
---
Autonomous ACP wakes that reply with `<done>...</done>` now end silently just like `end_turn_silent` instead of leaking into the chat as visible messages, and the wake prompt advertises both `end_turn_silent` and `<done>`.
<!-- zh -->
ACP 自主唤醒轮次返回 `<done>...</done>` 时现已与 `end_turn_silent` 一致地静默结束，不再泄漏为聊天窗口中的可见消息；同时唤醒提示词明确支持 `end_turn_silent` 与 `<done>` 两种静默结束方式。
