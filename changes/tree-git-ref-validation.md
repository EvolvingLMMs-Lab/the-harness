---
agent: patch
---
Validate Git ref, branch, tag, and remote arguments in `TreeGitRepo` to prevent option injection (such as `git diff --output=...` or `git branch -D`) and block `ext::` remotes.
<!-- zh -->
在 `TreeGitRepo` 中严格校验 Git ref、分支、标签与 remote 参数，阻止通过前导 `-` 注入 Git 选项（如 `git diff --output=...` 或 `git branch -D`）并禁用 `ext::` 协议。
