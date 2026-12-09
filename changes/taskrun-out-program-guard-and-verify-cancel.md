---
core: patch
---
Enforced `action_guard("python", ...)` in `TaskRun._out_program` so XML `<python>` blocks cannot bypass Behavior Tree `action_stop` rules, and changed native `verify` `ThoughtCancelled` fallback reason from invalid `"event"` to `"verify"` (in `decisions.REASONS`).
