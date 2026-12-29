---
agent: patch
---
`Agent.restore` in Python raises a `harness.sdk.Problem` with `reason`, `fix` and `code` when a backup is refused (the identity is here already, a wrong passphrase, a file that is no backup), as the documentation says, where it raised a bare `ValueError`.
<!-- zh -->
Python 里的 `Agent.restore` 在备份被拒绝时（这里已有这个身份、口令不对、文件不是备份）抛出带 `reason`、`fix` 和 `code` 的 `harness.sdk.Problem`，和文档写的一致；原来抛出的是普通的 `ValueError`。
