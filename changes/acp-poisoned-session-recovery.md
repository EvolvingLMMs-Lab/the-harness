---
external-agents: patch
---

Recover ACP conversations from poisoned INVALID_ARGUMENT (400) trajectories by purging the broken remote session handle and retrying once on a fresh session with continuity reference when no tools have executed.
