---
core: patch
---
A program of the agent now waits for you before it opens the harness's own config.toml, where your keys are kept, or the sign-ins of Codex, the GitHub CLI, Docker and npm, as it already did for `.env` and `.ssh`.
<!-- zh -->
agent 的程序打开 Harness 自己存放密钥的 config.toml，或 Codex、GitHub CLI、Docker、npm 的登录文件之前，现在都会先等你确认，和 `.env`、`.ssh` 一样。
