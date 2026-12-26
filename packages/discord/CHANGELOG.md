# Changelog

## 0.3.0

- Each account you connect to an identity, and each MCP server, is an object of the App in the agent's world: `/App/slack` contains the conversations there, and what can be done there are its programs. The agent can install what comes with the app by itself, or asks you to; you give the token, which never enters its world. Who comes in is decided there. A person or a group that writes first waits until you admit them, in Settings › Channels or with `/channels` in the terminal chat; pairing codes and owner codes are gone, and whoever was let in before still is. What the agent may do there without asking is yours to change too. An account can be disconnected, with everything in it kept, or removed. Pictures and files go both ways on Telegram, Discord, Slack, Feishu, QQ, Matrix and by email. The setting for what wakes the agent is gone: every message and notification reaches its world, and the agent decides. `the-harness channels groups`, `pair` and `owner-code` are gone: `who` shows who comes in, and no command decides it, because an agent can execute commands too.

## 0.2.0

- Add the `discord` Bot channel package with Gateway WebSocket events, owner binding, DM pairing policies, guild channel/thread modes, and safe 2,000-character message chunking.
