---
mcp-example: patch
---
The `mcp-units` example server answers a call to a tool it does not have with an error, and `convert` answers a value that is not a number (null, true, text), an integer too large to be one, or a result too large to be a number with a tool error instead of dropping the connection, converting it, or sending `Infinity`. Arguments or params that are not an object (a list of positional arguments) are answered with an invalid-params error instead of dropping the connection.
