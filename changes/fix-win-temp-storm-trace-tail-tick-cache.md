---
core: patch
agent: patch
---
Fix Windows kernel temp-dir permission retry storms (10,000x `mkdtemp`/`mkstemp` loops flooding `events.jsonl`), switch `Trace(..., append=True)` to O(1) tail recovery instead of full-file JSON parsing, and add file-stat caching for idle per-second agent tick reads (`ExperienceStream`, `MaintenanceEngine`, and `Identity.workspace_snapshot`).
