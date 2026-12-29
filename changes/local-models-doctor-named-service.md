---
local-models: patch
---
`the-harness doctor NAME` checks the service it names: without a deploy file it places it as `the-harness up` would, shows whether it is installed, and is not ready when the service is off on this machine or in the deploy file. `the-harness fetch` of an unknown name lists the services instead of printing a `KeyError`.
