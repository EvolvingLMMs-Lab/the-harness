---
core: patch
---

- Unify `IdentitySettings` (`src/harness/settings.py`) and `/api/settings/identity/{id}` (`src/harness/host/http.py`) onto the same `agents_root` (`HARNESS_HOME/agents`) used by `HostServer` and `harness_agent.memory.state.Identity`, fixing a path split where per-identity settings (such as `agent.model`) were written under `<data>/agents/<id>/settings.toml` while agent runtimes read `<cache>/agents/<id>/settings.toml`.
- Keep backward-compatible read fallback from legacy `<data>/agents/<id>/settings.toml` until the next update migrates overrides to the canonical location.
