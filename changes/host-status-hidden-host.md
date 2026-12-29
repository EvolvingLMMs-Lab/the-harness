---
core: patch
---
`the-harness host status` says that a session host runs while its address file is damaged or empty, with its process, instead of saying that none runs; `--json` gives its `pid` and a `url` of null.
<!-- zh -->
地址文件损坏或为空时，`the-harness host status` 会说明后台服务仍在运行并给出进程号，不再说没有后台服务在运行；`--json` 给出它的 `pid`，`url` 为 null。
