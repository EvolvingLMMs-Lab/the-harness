---
core: patch
---
A `host.json` left behind with something other than an address in it, such as a list, no longer makes `the-harness host`, `host start`, `host stop` and `status` end with a traceback: it counts as no address, and the next start writes a new one.
<!-- zh -->
残留的 `host.json` 里如果不是地址（比如是一个列表），`the-harness host`、`host start`、`host stop` 和 `status` 不再以 traceback 结束：它被当作没有地址，下次启动会写入新的。
