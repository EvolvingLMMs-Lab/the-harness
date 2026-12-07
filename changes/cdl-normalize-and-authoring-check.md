---
agent: patch
---

Preserve concrete literal argument case in `normalize_cdl_achieves` and `cdl_achieves_equivalent` (matching `cdl_goal_matches` so case-distinct literal goals like `file.exists(/Tmp/A)` and `file.exists(/tmp/a)` stay distinct in fallback growth and `same_goal_scattered` audits while predicate names and formal `params` remain case-insensitive), and validate `check_code` / `check_path` against the shared L4 read-only Python AST guard at `learn_skill` authoring time while retaining runtime `_evaluate_cdl_check` enforcement.
