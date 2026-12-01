---
core: patch
---
An installed harness (the PyPI or uv tool install, the app) loads its packages' host modules again. The session host knew the packages but not their folders on the import path, so `the-harness doctor` said the agent, computer, external-agents and workspace packages "did not import" and their features were missing; only a source checkout worked.
