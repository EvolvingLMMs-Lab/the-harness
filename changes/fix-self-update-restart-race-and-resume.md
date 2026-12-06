---
app: patch
agent: patch
---

Fix a concurrency race in desktop self-update guard reconciliation (`reconcile_self_update_guard` and `Life.notify_self_update_resumed`) that could fire duplicate post-restart wakeups or circuit-breaker trips on boot, and render objective `resumed_after_restart` metadata cleanly on restart wakes while keeping autonomous self-update restarts private by default.
