---
agent: patch
---
`--identity` and `--json` given before a subcommand of `the-harness calendar`, `tasks`, `commons`, `feeds`, `showcase`, `channels` or `library` are no longer dropped: `the-harness calendar --identity work add ...` acts on `work`, as `the-harness calendar add ... --identity work` does. The same holds for `--from`, `--to` and `-q` before `calendar list`.
<!-- zh -->
在 `the-harness calendar`、`tasks`、`commons`、`feeds`、`showcase`、`channels`、`library` 的子命令之前给出的 `--identity` 和 `--json` 不再被丢掉：`the-harness calendar --identity work add ...` 作用于 `work`，与 `the-harness calendar add ... --identity work` 相同。`calendar list` 之前的 `--from`、`--to` 和 `-q` 也一样。
