---
app: patch
---

Prevent stale `after=` chat cursors (`app.last['main']`) from leaking across Ghost Bot identity switches by introducing a monotonic `identityEpoch`, updating `app.identity` and resetting per-identity state before awaiting `loadIdentity()`, and isolating in-flight `pull()` / `read()` / SSE stream updates per epoch.

<!-- zh -->

修复浏览器/桌面端直接切换 Ghost Bot 身份时，旧身份在途轮询或 SSE 回包把原 `main` 对话的 `after=` 游标重新写回 `app.last['main']`、导致新身份主对话空白或漏历史的问题：引入单调递增的 `identityEpoch`，在切换身份时立即更新 `app.identity` 并清空游标与在途 `pulling` 状态，同时隔离跨身份的 `read()` / `applyChatPayload()` / SSE 回调。
