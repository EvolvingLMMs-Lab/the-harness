---
agent: patch
---
Connected channel spaces (`github`, `qq`, `watch`, and other Agent Space Protocol channels) now route addressed notifications, `@`-mentions, and explicit Behavior Tree event rules out of the box without switching `spaces.<account>.proactive` away from its default `"off"`, while keeping unaddressed channel traffic off `unhandled_world` and honoring explicit `"off"` mutes.
<!-- zh -->
已连接的渠道空间（`github`、`qq`、`watch` 及其他 Agent Space Protocol 渠道）现在开箱即可路由点名通知（`addressed`）、`@` 提及与显式行为树事件规则，无需手动将默认的 `spaces.<account>.proactive` 从 `"off"` 改开；未点名的渠道消息仍不会触发 `unhandled_world` 误唤醒，显式设为 `"off"` 静音时仍保持完全静默。
