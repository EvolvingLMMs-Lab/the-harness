---
agent: minor
---

Wire instructions-only declarative `SKILL.md` behaviors carrying `achieves` and `check` into single-step host-verified `achieve_hole` verification, enrich `skill.unachieved` events with objective step metadata (`step_kind`, `step_index`, `attempts`, `max_attempts`, `hole_id`), and split the default Behavior Tree `skill.unachieved` wake route into `skill_unachieved_model_step` (exhausted model-dependent steps) and `skill_unachieved` (program/fallback steps).
