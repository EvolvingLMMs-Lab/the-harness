---
agent: patch
---
Guard `ObjectiveBroadcastField.ingest_event` so events with `caused_by.kind == "exogenous"` always route to the exogenous entropy track and never inflate empowerment even if a producer populates `action`.
