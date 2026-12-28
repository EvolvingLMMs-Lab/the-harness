---
agent: patch
---
`the-harness commons write-file` with the path of a file that exists says that the file exists, and leaves it as it is. Before, it printed `KeyError: 'file'`.
<!-- zh -->
`the-harness commons write-file` 的路径已有文件时，现在会说明该文件已存在，并保持文件不变。以前它输出 `KeyError: 'file'`。
