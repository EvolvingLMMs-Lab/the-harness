---
core: patch
---
`the-harness host status --json` prints JSON also while no session host runs: `null`, as `host` is in `the-harness status --json`. Before, it printed a sentence.
<!-- zh -->
没有会话主机在运行时，`the-harness host status --json` 也输出 JSON：`null`，和 `the-harness status --json` 里的 `host` 一样。以前它输出一句话。
