---
agent: patch
app: minor
---

Implement classic chat-app live presence, typing, and background-working indicators in Messages:

- **Restore broken realtime event wiring**: Subscribe `'talk.typing'` in `app.js` `PLATFORM_EVENT_TYPES`, parse nested `evt.payload.presence` on `presence.updated` in `talk.js`, forward full partner runtime state (`asleep`, `approvals`, `busy`, `paused`) from `_pulse()` via `unified_shell.js`, and emit lightweight `phase` (`thinking` | `working` | `typing`) in `talk_bridge.py` without exposing tool logs.
- **Four-touchpoint classic IM UI** (`talk.js`, `talk_logic.js`, `talk.css`):
  - In-feed bottom typing/working bubble (`.tk-typing-slot` / `.tk-typing-bubble`) with 3-dot wave animation, progressive long-turn reassurance (pure dots 0–4s, `正在思考…`/`正在处理…` 4–20s, `仍在处理中…` 20s+), multi-avatar group stacking, and scroll-respectful insertion.
  - Upgraded chat header (`.tk-head-id`) with 28px avatar, status dot, and clear active vs ambient state (`正在输入…`, `正在处理…`, `等待你的批准`, `已暂停`, `睡眠中`, `忙碌中`, `在线`, `离线`).
  - Thread list avatar status dots (`.tk-avatar-dot`) and prioritized live summary (`[草稿]` > `[有人@你]` > live typing/working > `[待批准]` > muted unread > preview).
  - Scroll-up `.tk-end` typing indicator and single mutually-exclusive status banner slot (`no model` > `waiting_approval` > `paused` > `sleeping`) with direct action buttons.
