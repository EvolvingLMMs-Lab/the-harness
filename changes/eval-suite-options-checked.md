---
eval: patch
---
`the-harness run --dry-run` refuses the suite options the run itself refuses (`--workspaces` with `--gpus` or `--workers-per-gpu`, a workspace count below 1). A `--workers-per-gpu` below 1 and a `--max-total-cost-usd` (or `budget.max_total_cost_usd`) that is not positive are errors instead of a suite with no slots and a cap that was silently dropped.
