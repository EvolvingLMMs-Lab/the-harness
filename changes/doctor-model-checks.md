---
core: patch
local-models: patch
---
`the-harness status` and `the-harness doctor` report a model provider in `config.toml` that is not text (a list, a number) as a configuration error instead of stopping with a traceback. `the-harness doctor` fails when the model comes from an agent that is not connected here, with the command that connects it. It no longer asks for a key named `None` when the model is an agent's.
