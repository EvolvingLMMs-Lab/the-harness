---
agent: patch
---

Fix Commons room creation for non-ASCII (e.g. Chinese) room names and mixed names sharing an ASCII prefix so they generate deterministic filesystem-safe slugs and disambiguated room IDs instead of silently collapsing onto `#lounge` or an existing room.
