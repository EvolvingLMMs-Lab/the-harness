---
core: minor
app: minor
agent: minor
---
Unified App core platform services (`src/harness/app_services/`) and SQLite WAL persistence (`<data>/app/platform.sqlite3`) for all eight App capabilities (Talk DM, Group Chat, Moments, Calendar, Browser & Subscriptions, Terminal, Showcase, Tasks Bulletin Board), partner directory, global search, and filtered SSE/polling event stream (`/api/events/stream`, `/api/events`), with lossless `sessions/chats.db` read/search/continue compatibility, single-store delegation for deprecated `/api/agent/{moments,calendar,showcase}` routes, and zero imports from `packages/app` to `packages/agent`.
