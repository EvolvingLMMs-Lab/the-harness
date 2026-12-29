---
mcp-example: patch
---
The `mcp-units` example server answers a call to a tool it does not have with an error, and `convert` answers a value that is not a number (null, true, text) or a result too large to be a number with a tool error instead of dropping the connection, converting it, or sending `Infinity`.
