---
core: patch
---
`the-harness host stop` stops a running host whose `host.json` was damaged or removed: it waits for the host to write the file again. If the host cannot be found in time, the command fails and names the process. Before, it printed `no session host runs` and exited with status 0 while the host went on.
<!-- zh -->
`host.json` 损坏或被删除时，`the-harness host stop` 也能停掉仍在运行的 host：它会等 host 重新写出该文件。如果没能及时找到 host，命令会失败并指出进程号。以前它会输出 `no session host runs` 并以状态 0 退出，而 host 仍在运行。
