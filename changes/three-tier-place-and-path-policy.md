---
core: patch
agent: minor
---
Adopt a three-tier autonomous access default: connected project workspaces (`folder`/`ssh`) default to `do`, unconnected non-sensitive directories default to read-only (`learn`) during autonomous turns, and sensitive spaces (`space`/`desktop`/`browser`) plus credential paths (`~/.ssh`, `~/.aws`, `.env`, etc.) default to `off`/refused.
<!-- zh -->
采用三层自主权限默认策略：已接入的项目目录（`folder`/`ssh`）默认 `do`，未接入的非敏感目录在自主轮次中默认只读（`learn`），敏感空间（`space`/`desktop`/`browser`）及凭证路径（`~/.ssh`、`~/.aws`、`.env` 等）默认 `off`/拒绝访问。
