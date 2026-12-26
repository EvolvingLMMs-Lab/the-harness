---
agent: minor
workspace: patch
core: patch
---
A folder, or a machine over SSH, that you connect is a workspace of the Terminal in the agent's world. The agent has commands executed there and reads what became of them, each workspace with its own commands. What you connected before is there once the world is opened. A message can be about a workspace, yours or the agent's, and the conversation can be shown with only those. When such a message wakes the agent, it has the instruction files of the place (AGENTS.md, CLAUDE.md) before it, as they are then; when a command that is over there wakes it, it has them too. A workspace that is disconnected stays, with its commands, and is the same one when it is connected again. A folder that holds the work directory of an agent, or is in one, cannot be connected. For frontends: `/api/agent/workspaces`, and `about` for `say`, `chat`, `stream`, `chats` and `stop`.
<!-- zh -->
你接进来的文件夹，或者通过 SSH 接进来的机器，现在是 Agent 的世界里 Terminal 的一个工作区。Agent 可以在那里执行命令、读结果，每个工作区有自己的命令。以前接进来的，打开世界时会带进来。一条消息可以是关于某个工作区的，你发的和 Agent 发的都行，对话也可以只显示这些消息。这样的消息唤醒 Agent 时，它已经看到那个位置当时的说明文件（AGENTS.md、CLAUDE.md）；那里的命令执行完唤醒它时，也同样看得到。断开的工作区会留着，命令也在；再接进同一个位置还是同一个。包含某个 Agent 的工作目录的文件夹，或在它里面的文件夹，不能接进来。界面可用的接口：`/api/agent/workspaces`，以及 `say`、`chat`、`stream`、`chats`、`stop` 的 `about`。
