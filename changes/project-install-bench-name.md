---
core: patch
---
`the-harness install --project NAME` adds the package to the project's `harness.toml` and `harness.lock` when NAME is also a bench you already have (workspace, computer), where it only prepared the bench's environment before.
