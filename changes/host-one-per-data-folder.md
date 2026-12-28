---
core: patch
---
Only one session host runs for a data folder. Two `the-harness host serve` started at the same moment no longer both go on: the second ends and names the first. A host whose `host.json` was damaged or removed while it ran is no longer joined by a second one: `the-harness host start` says which process still runs, and that host writes its address again within a minute, so `host status` and `host stop` find it.
<!-- zh -->
一个数据目录只运行一个 session host。同时启动两个 `the-harness host serve` 时不再两个都继续运行：后一个退出，并指出前一个。host 运行期间 `host.json` 被损坏或删除时，不会再启动第二个 host：`the-harness host start` 会说明仍在运行的是哪个进程，原来的 host 在一分钟内重新写入地址，`host status` 和 `host stop` 又能找到它。
