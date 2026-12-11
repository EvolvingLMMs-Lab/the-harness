---
app: patch
---

Fix a desktop app chat feed UI regression where an actively running delegated sub-chat turn could collapse into a premature settled summary (e.g. `已工作 1 秒 · 2 项操作` / `Worked for 1 s · 2 actions`) while still running: restrict `silentBgRunning` to true background wake kinds (`wake`, `review_only`, `dream_only`), prevent non-live `activity()` summaries with pending actions from computing settled durations or showing `Worked for`/`Done`, and fold unmatched non-`task` `outcome` records into an open synthetic task timeline.
