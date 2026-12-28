---
agent: patch
core: patch
---
`--identity` and `--json` given before a subcommand of `the-harness calendar`, `tasks`, `commons`, `feeds`, `showcase`, `channels` or `library` are no longer dropped: `the-harness calendar --identity work add ...` acts on `work`, as `the-harness calendar add ... --identity work` does. The same holds for `--from`, `--to` and `-q` before `calendar list`. `the-harness library --json tree` and `the-harness library --identity work memory` show the identity's tree and memory instead of failing as `library show`.
<!-- zh -->
在 `the-harness calendar`、`tasks`、`commons`、`feeds`、`showcase`、`channels`、`library` 的子命令之前给出的 `--identity` 和 `--json` 不再被丢掉：`the-harness calendar --identity work add ...` 作用于 `work`，与 `the-harness calendar add ... --identity work` 相同。`calendar list` 之前的 `--from`、`--to` 和 `-q` 也一样。`the-harness library --json tree` 和 `the-harness library --identity work memory` 显示该身份的行为树和记忆，不再当作 `library show` 报错。
