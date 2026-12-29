---
core: patch
---
`the-harness host stop` says `✓ stopped` once the host's process has ended, so a command that needs an identity offline, such as `the-harness agent delete`, works right after it. Two `host stop` at once both report the stop. Before, one of them printed a connection error, and a delete right after a stop could be refused because the old host still held the identity.
<!-- zh -->
`the-harness host stop` 在 host 进程真正结束后才显示 `✓ stopped`，所以紧接着运行需要身份离线的命令（例如 `the-harness agent delete`）可以成功。同时运行两个 `host stop` 时两个都报告已停止。以前其中一个会输出连接错误，而停止后立刻删除身份可能因为旧 host 仍占用该身份而被拒绝。
