---
agent: patch
---
Fixed `MaintenanceEngine._evict_oldest_maintenance_entry()` ignoring `place`/`chat` and reporting false eviction success, fixed `run_update_memory()` readback verification using flattened `identity.memory()` instead of exact-scope `memory_entry()`, and fixed `run_evolve_tree()` reading `"replayed"` instead of `"replayed_events"`.
