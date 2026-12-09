---
core: patch
---
Removed `"merge"` and `"steer"` from TUI `SESSION`-only command restriction so `AgentChat` worktree `/merge` and live `/steer` are reachable, and aligned TUI `/calendar` repeat options with backend `(None, "daily", "weekly")` while coercing `"does not repeat"` (`""`) to `None`.
