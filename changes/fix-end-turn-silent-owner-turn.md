---
core: patch
agent: patch
external-agents: patch
---

Refuse `end_turn_silent` on direct 1:1 private owner message turns across both ACP and native API backends so an accidental mid-turn call (such as waiting for a background task) cannot swallow the visible reply to the owner.
