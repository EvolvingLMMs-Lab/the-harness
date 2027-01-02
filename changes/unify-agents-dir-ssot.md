---
core: patch
app: patch
agent: patch
---
Unify `PartnerService`, `LegacyChatsDbAdapter`, `CalendarService`, `ShowcaseService`, and `AuthStore` agent discovery onto `HARNESS_HOME/agents` whenever `TaskServer` runs on the configured `HARNESS_DATA` directory (matching `harness_agent.memory.state.agents_root()`), materialize native partner identity files (`identity.json`, `IDENTITY.md`, `SOUL.md`, `USER.md`, `workspace/`) on `POST /api/partners` via a reverse-coupling-free provisioner hook, keep disk edits and `partners` metadata synchronized, and include `fingerprint`, `used_mb`, and `quota_mb` in `/api/app/about`.
