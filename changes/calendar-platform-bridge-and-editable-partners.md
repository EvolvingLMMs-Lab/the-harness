---
core: patch
agent: patch
app: patch
---

- Bridge `Life`'s `life.calendar` tool, prompt/blackboard calendar context, and `_calendar_due` wakeup scheduler directly to `platform.calendar` (`platform.sqlite3:calendar_events`) when running on a host with `server.platform.calendar` (preserving standalone `calendar.json` fallback when no platform is present), and re-arm the zero-polling wakeup loop via `platform.events` whenever UI or API calendar changes occur.
- Unlock multi-partner Calendar editing in the desktop UI by removing the single-agent `source !== app.identity.id` read-only lock and `· 只读` partner suffix, routing create/edit/drag/delete/open-conversation directly against the selected partner (`{ identity: source }`), syncing the left-rail budget meter on partner changes (hiding it cleanly in aggregate `全部`/`我` views), and rendering `[data-act="side-toggle"]` directly in `.pc-head` without the hidden `.cu-head` DOM-surgery hack.
