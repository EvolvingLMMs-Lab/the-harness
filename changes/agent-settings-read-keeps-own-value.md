---
core: patch
agent: patch
---
Reading one of an identity's settings by its name (`GET /api/agent/settings?identity=ID&key=section.key`) no longer removes the value the identity has of its own, and a GET that also gives a `value` reads instead of writing it; only a POST changes a setting. A package's route tells a GET by `data.read_only`.
