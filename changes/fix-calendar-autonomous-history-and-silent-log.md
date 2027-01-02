---
agent: patch
---

Restore autonomous run, learning, and sleep/pause history on the Calendar view and log substantive silent autonomous turns:

- Merge non-planned execution history (`done`, `live`) and `paused_own`/`paused`/`asleep` flags from `found.calendar.week(...)` alongside planned events from `server.platform.calendar` in `/api/agent/calendar` instead of returning hardcoded `"done": []`.
- Record substantive silent autonomous turns (turns with `task_step` work and a non-empty `done` note) in `Life._logged()` so silent research/writing runs appear on the Calendar timeline.
