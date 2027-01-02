---
core: patch
agent: patch
app: patch
---
Unify pending agent approvals with the host approval store (`auth.sqlite3`) and `EventBus` so waiting `Life` turns appear in `/api/approvals` and unblock immediately when decided from either API; reconcile partner deletion, retirement, avatars, appearance mirroring, workspace fallback paths, and owner profile persistence across disk and SQLite; and apply HTML/JS `text/plain` downgrade and SVG `Content-Disposition: attachment` safety headers to platform attachment downloads.
