---
app: minor
agent: minor
---

Add L4-controlled autonomous desktop self-update (pp.agent_self_update, default off) and the private life__app_update(op="status|check|restart") host tool, enforcing signed-ready verification, idle-only non-interrupting restarts (waiting for all sessions idle and owner inactive), post-restart wakeup (esumed_after_restart), and a 2-failure crash-loop circuit breaker (self-update-guard.json) that automatically disables self-update and alerts the owner.
