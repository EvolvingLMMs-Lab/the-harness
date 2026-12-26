---
core: minor
agent: minor
app: minor
telegram: minor
discord: minor
slack: minor
feishu: minor
qq: minor
dingtalk: minor
matrix: minor
email: minor
github: minor
watch: minor
---
Each account you connect to an identity, and each MCP server, is an object of the App in the agent's world: `/App/slack` contains the conversations there, and what can be done there are its programs. The agent can install what comes with the app by itself, or asks you to; you give the token, which never enters its world.

Who comes in is decided there. A person or a group that writes first waits until you admit them, in Settings › Channels or with `/channels` in the terminal chat; pairing codes and owner codes are gone, and whoever was let in before still is. What the agent may do there without asking is yours to change too. An account can be disconnected, with everything in it kept, or removed.

Pictures and files go both ways on Telegram, Discord, Slack, Feishu, QQ, Matrix and by email. The setting for what wakes the agent is gone: every message and notification reaches its world, and the agent decides. `the-harness channels groups`, `pair` and `owner-code` are gone: `who` shows who comes in, and no command decides it, because an agent can execute commands too.
<!-- zh -->
接到身份上的每个账号和每个 MCP 服务，现在都是这个 Agent 的世界里 App 的一个对象：`/App/slack` 里是那里的对话，那里能做的事是它的程序。随产品带着的东西 Agent 可以自己装，或者请你装；令牌由你给，不进它的世界。

谁能进来在那里决定。第一次来的人和群要等你放行：在“设置 › 渠道”，或者终端聊天的 `/channels`。配对码和主人码没有了，以前放行过的仍然放行。Agent 在那里做什么不用先问，也由你改。账号可以断开（里面的内容都留着），也可以移除。

Telegram、Discord、Slack、飞书、QQ、Matrix 和邮件可以收发图片和文件。“哪些唤醒 Agent”的设置没有了：每条消息和通知都到它的世界里，由它自己决定。`the-harness channels groups`、`pair`、`owner-code` 没有了：`who` 显示谁能进来，没有命令能决定它，因为 Agent 也能执行命令。
