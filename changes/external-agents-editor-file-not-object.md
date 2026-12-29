---
external-agents: patch
---
`the-harness agents import-editor` refuses an editor file that holds a JSON array or another value that is no object, saying it has no named ACP servers, instead of failing with a traceback.
