---
core: minor
agent: minor
app: minor
---
The left column lists the workspaces of the agent: folders, and machines over SSH. Opening one shows the messages about it and the commands that were executed there, by time, with their output; what you say there is about it, and in the main conversation it carries the name of the workspace. The files, the changes and the terminal beside the conversation are those of the open workspace. One that is disconnected stays in the list and can be connected again. The terminal chat has `/workspaces`, and the command line `the-harness agent workspaces` and `--workspace` for `say` and `stop`. A group chat is no longer linked to a workspace, and changes of a folder are no longer watched. A message that is being sent now shows when it was sent, the names of the pages are no longer cut in English, and the behavior tree page names itself once.
<!-- zh -->
左栏列出 Agent 的工作区：文件夹，以及通过 SSH 连接的机器。打开一个，看到关于它的消息和在那里执行过的命令，按时间排，命令带输出；在那里说的话就是关于它的，在主对话里会带上工作区的名称。对话旁边的文件、改动和终端，是打开的那个工作区的。断开的工作区留在列表里，可以再连接。终端聊天有 `/workspaces`，命令行有 `the-harness agent workspaces`，`say` 和 `stop` 可以带 `--workspace`。群聊不再绑定工作区，也不再监视文件夹的变化。正在发送的消息发出后会更新状态，英文界面左栏的页面名称不再被截断，行为树页面的名称不再出现两次。
