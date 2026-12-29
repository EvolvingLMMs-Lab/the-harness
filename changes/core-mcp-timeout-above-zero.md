---
core: patch
---
An MCP server's timeout has to be a number of seconds above 0: a timeout of 0, with which the server could never start, is refused when it is saved.
