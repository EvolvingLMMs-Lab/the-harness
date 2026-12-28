---
agent: patch
---
`the-harness agent restore --replace` over an identity that is open in the running app or host shows the restored conversations at once. Before, the host kept reading and writing the identity that was set aside until it was restarted. An identity that is alive in another process is refused before anything is replaced.
<!-- zh -->
用 `the-harness agent restore --replace` 覆盖正在运行的应用或 host 里打开着的身份时，恢复出来的对话马上就能看到。以前 host 在重启之前一直读写被换下来的那个身份。身份在别的进程里运行时，恢复会在替换任何东西之前被拒绝。
