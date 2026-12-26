# Changelog

## 0.3.0

- Each account you connect to an identity, and each MCP server, is an object of the App in the agent's world: `/App/slack` contains the conversations there, and what can be done there are its programs. The agent can install what comes with the app by itself, or asks you to; you give the token, which never enters its world. Who comes in is decided there. A person or a group that writes first waits until you admit them, in Settings › Channels or with `/channels` in the terminal chat; pairing codes and owner codes are gone, and whoever was let in before still is. What the agent may do there without asking is yours to change too. An account can be disconnected, with everything in it kept, or removed. Pictures and files go both ways on Telegram, Discord, Slack, Feishu, QQ, Matrix and by email. The setting for what wakes the agent is gone: every message and notification reaches its world, and the agent decides. `the-harness channels groups`, `pair` and `owner-code` are gone: `who` shows who comes in, and no command decides it, because an agent can execute commands too.
- A comment on a GitHub issue or pull request is a message in the repository's group chat of the agent, from whoever wrote it. Any other notification of GitHub, Hugging Face, Overleaf or Weights & Biases is a new item of the agent's subscription to the page it is about, and does not reach the agent without one.

## 0.2.1

- Watching Overleaf projects no longer opens a console window when git polls their commits in the background on Windows.

## 0.2.0

- New `watch` package: new commits on your Overleaf projects, your Hugging Face notifications and the runs of your Weights & Biases projects that end are channels of an agent identity, read with the logins git, `hf` and `wandb` already keep and without a model. Each has a `wake` policy (`all` or `off`; for W&B `failed` by default, `all` or `off`).
