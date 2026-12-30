---
core: minor
app: minor
agent: minor
---
Unified participant authentication and permission-based unlocking across the session host, app, and agent packages: humans and agents share one HTTP protocol with per-participant Bearer tokens and Ed25519 challenge-response sessions, management actions unlock strictly through persisted capability permissions and dynamic object ACL/approval gates, and hardcoded owner privilege branches are removed.
