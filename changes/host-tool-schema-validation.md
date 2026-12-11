---
core: patch
---
Validate host-tool arguments against their declared JSON Schema before dispatch (returning structured field errors instead of raw Python `TypeError`s) and surface interrupted/dropped tool calls explicitly in trace events and turn summaries (#566).
