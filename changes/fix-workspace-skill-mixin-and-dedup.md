---
core: patch
workspace: patch
---

Fix the built-in `workspace` skill validation error ("its mixin must be in its own package (skills.workspace)") that caused it to appear as globally disabled in Customize, and deduplicate built-in locked skills from duplicate package rows in `TaskHost.skills()`.
