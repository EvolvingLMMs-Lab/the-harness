---
mcp-server: patch
---
`the-harness mcp serve --http --port` refuses a port outside 0 to 65535 with a usage error instead of a traceback.
