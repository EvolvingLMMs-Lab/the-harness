---
core: patch
agent: patch
---
Unify agent runtime Showcase, Feeds/Browser, Tasks Board, Moments legacy migration root, and global Search with `AppPlatform` (`platform.sqlite3`): bridge `life.showcase` to `platform.showcase`, bridge `life.feeds` and legacy `feeds.json` import to `platform.browser` (`browser_subscriptions`), bridge `life.task(...)` to see/claim/update `platform.tasks` (`app_tasks`), prevent invalid `POST /api/tasks` bulletin-board payloads from falling through to legacy `TaskHost`, fix `MomentsService` legacy migration/media fallback under `agents_root.parent / "moments"` plus `/api/agent/artifact_preview` platform lookup, and ensure `/api/search` covers unified tables without dropping older migrated items.
