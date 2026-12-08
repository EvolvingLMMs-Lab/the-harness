---
agent: patch
core: patch
---

Separate factual closure bookkeeping from demotion and zero-LLM promotion guards for CDL declarative instructions-only behaviors (`step_kind="declarative_behavior"`): record truthful `uses`, `last_used`, `achieved`/`unachieved`/`checked`, and `achieve_rate` once per positive closure or exhausted run with `allow_demote=False` across `Learner` and `Learning`, surface `last_used` on `Learning.skills()` rows, and allow goal-based lookup of declarative behaviors via `find_skills_achieving(..., executable_only=False)` while keeping default 0-LLM auto-fill (`executable_only=True`) and `is_executable_skill_row()` BT promotion guards intact.
