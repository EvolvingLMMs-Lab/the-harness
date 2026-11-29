---
workspace: patch
---
Workspace conversations now include the target `shell` and initial `git` branch/head/dirty snapshot in `Workspace state`, and inherit non-secret developer environment variables (such as `SSH_AUTH_SOCK`, `GIT_SSH`, proxies, and virtualenvs) while still scrubbing secrets and controller Python/Harness variables.
<!-- zh -->
工作区对话现会在首轮 `Workspace state` 中直接提供目标 `shell` 与初始 `git` 分支/HEAD/变更快照，并在保留清理密钥与控制器 `PYTHONPATH`/`HARNESS_*` 隔离的前提下继承开发环境变量（如 `SSH_AUTH_SOCK`、`GIT_SSH`、代理和虚拟环境），减少开局盲猜试错。
