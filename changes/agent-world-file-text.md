---
agent: minor
---
A file in an agent's world can be read and written as text: `read(text=true)`, `write(text="...")` and, in a directory, `create(name="...", text="...")`. Reading a file as text that is not UTF-8 fails and says so. Bytes work as before.
<!-- zh -->
Agent 的世界里，文件可以按文字读写：`read(text=true)`、`write(text="...")`，在目录里是 `create(name="...", text="...")`。文件不是 UTF-8 时按文字读会失败并说明原因。按字节的用法不变。
