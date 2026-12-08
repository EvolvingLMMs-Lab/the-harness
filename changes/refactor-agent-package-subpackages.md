---
---

Reorganized `packages/agent/harness_agent/` from 36 flat root modules into 6 cohesive subpackages (`tree/`, `runtime/`, `memory/`, `places/`, `safety/`, `identity/`), leaving only thin package entrypoints at the package root with a zero-duplication compatibility alias loader for legacy `harness_agent.<module>` imports.
