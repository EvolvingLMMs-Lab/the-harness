---
core: patch
---
`the-harness run rpc` ends quietly when the program that drives it stops reading its output, as the example driver does once a turn is over. Before, it printed a `BrokenPipeError` traceback after the answer.
<!-- zh -->
驱动 `the-harness run rpc` 的程序不再读取输出时（例如示例脚本在一轮结束后），它会安静地结束。以前它会在回答之后打印 `BrokenPipeError` 的 traceback。
