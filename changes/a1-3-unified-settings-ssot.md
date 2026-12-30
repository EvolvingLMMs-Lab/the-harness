---
core: minor
app: minor
agent: patch
---
Unified settings catalog and dual-scope (`global` vs `identity`) SSOT across `src/harness/settings.py` + `packages/*/settings.toml`, HTTP endpoints (`GET /api/settings/schema`, `GET/PATCH /api/settings/global`, `GET/PATCH /api/settings/identity/{partner_id}`), Desktop GUI, Terminal TUI, and CLI. Moved `rules`, `skills`, and `mcp` back to global Settings, enforced field-declared scope routing and atomic cross-scope rejection (`400 invalid_request`), guarded against late partner save writebacks, and locked cross-surface parity with contract tests.
