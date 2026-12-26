# Changelog

## 0.3.0

- Each account you connect to an identity, and each MCP server, is an object of the App in the agent's world: `/App/slack` contains the conversations there, and what can be done there are its programs. The agent can install what comes with the app by itself, or asks you to; you give the token, which never enters its world. Who comes in is decided there. A person or a group that writes first waits until you admit them, in Settings › Channels or with `/channels` in the terminal chat; pairing codes and owner codes are gone, and whoever was let in before still is. What the agent may do there without asking is yours to change too. An account can be disconnected, with everything in it kept, or removed. Pictures and files go both ways on Telegram, Discord, Slack, Feishu, QQ, Matrix and by email. The setting for what wakes the agent is gone: every message and notification reaches its world, and the agent decides. `the-harness channels groups`, `pair` and `owner-code` are gone: `who` shows who comes in, and no command decides it, because an agent can execute commands too.
- Add emoji reaction ACK verbs (`feishu.react`, `feishu.unreact`, plus optional `ack_emoji` auto-ACK), Card JSON 2.0 sending (`feishu.send_card`, `feishu.reply_card`), and CardKit v1 streaming card updates (`feishu.stream_start`, `feishu.stream_update`, `feishu.stream_finish`) to the Feishu/Lark channel.
- Ensure idle Feishu WebSocket gateway workers exit promptly when their parent space process exits (via a stdin EOF sentinel pipe) and synchronously reap the worker on space shutdown, preventing orphaned workers from stealing messages under Feishu's multi-connection round-robin delivery.
- On Windows, the session host and every Python process The Harness starts open Python's own files in their real folder. In an environment made by uv they went through a directory link, which on some versions of Windows used up the computer's memory over days.

## 0.2.1

- Handle broken stdout pipes cleanly in the Feishu WebSocket gateway worker so it exits non-zero instead of leaving unhandled disconnect or event errors, allowing the parent space to reconnect automatically.

## 0.2.0

- Add a Feishu / Lark bot channel using WebSocket event delivery, with owner binding, private-message pairing, group mention policies, threaded replies and in-memory tenant token refresh.
