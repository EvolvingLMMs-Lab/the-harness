---
core: patch
---
Importing MCP servers from JSON keeps a comma inside a quoted value: an argument such as `[a-z,]` no longer arrives as `[a-z]`. Trailing commas outside strings are still accepted.
<!-- zh -->
从 JSON 导入 MCP 服务器时，引号里的逗号保持原样：`[a-z,]` 这样的参数不再变成 `[a-z]`。字符串之外的尾随逗号仍然可以写。
