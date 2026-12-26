---
agent: patch
core: patch
---
A budget given for one task holds when the limits of the settings are unlimited, which they are by default. `read_file` takes a limit of up to 256,000 bytes in an SSH workspace, as in one on this computer. `the-harness agent retire` and `unretire` no longer report a failure after they succeeded when their output goes to a file or a pipe in a code page without ✓.
<!-- zh -->
设置里的上限为不限（默认就是不限）时，单个任务指定的预算现在会生效。SSH 工作区里的 `read_file` 每次最多可读 256,000 字节，和本机工作区一致。输出重定向到文件或管道、而代码页里没有 ✓ 时，`the-harness agent retire` 和 `unretire` 不会再在成功之后报告失败。
