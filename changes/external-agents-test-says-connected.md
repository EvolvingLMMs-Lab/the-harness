---
core: patch
external-agents: patch
---
`the-harness agents test` says that the agent connected, which is what it checks, instead of printing a reply (`ok`) the agent never sent; with `--json` its `reply` is empty, and the terminal chat's test of an agent says it connected.
