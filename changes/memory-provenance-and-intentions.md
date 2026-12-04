---
agent: minor
app: minor
---

Replace global memory revision conflicts with per-key optimistic concurrency, raise single-entry limit to 2,000 characters with explicit actual/limit errors, extend dreaming consolidation and `_known_memories` to cover `chat` scope with structured change receipts, expose SSOT Memory <-> Behavior Tree provenance (`[key | via node]`, `why_loaded`, `mounted_by`) across context assembly, `life__recall`, and the App Memory panel, and make `life__intend(op="complete")` idempotent for auto-consumed one-shot intentions.
