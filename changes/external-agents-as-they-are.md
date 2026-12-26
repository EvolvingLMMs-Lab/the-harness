---
core: minor
agent: minor
external-agents: minor
app: minor
---
Any external agent that speaks ACP can be the model of an Agent, and it executes there as you have it: with its own tools, mode, sandbox, settings, instructions, memory and MCP servers, signed in where you are signed in. It works in the Agent's work directory, so the files it writes there are the Agent's. Commands it executes itself, and what it does elsewhere, are listed in the Terminal or the workspace as done by the model itself, and are in the Agent's memory. When it asks for a permission, it gets it where the Agent may execute commands without asking; else the request is beside the other requests of the Agent, with the options that it gives, and is refused if nobody answers in two minutes. Each wake is a process and a session of its own that ends with all it started, and is not kept in your history. At most 4 execute at once (`agent.wakes_at_once`), the others wait for their turn. When your account reaches a limit, the Agent does not try again until the limit resets or you choose another model, and the state says when that is; a use that is billed as extra usage is called that. The `claude` and `codex` command lines that a task starts as sub-agents no longer inherit API keys and the name of the host program from your environment. A question it would ask its user is answered as reaching nobody.

What breaks: the state "model unusable" is gone.
<!-- zh -->
任何支持 ACP 的外部智能体都能作为 Agent 的模型，并且照你平时用的样子执行：它自带的工具、模式、沙箱、设置、说明文件、记忆和 MCP 服务都在，登录也用你原来的。它在 Agent 的工作目录里工作，写在那里的文件就是 Agent 的。它自己执行的命令、在别处做的事，列在 Terminal 或那个工作区里，写明由模型自己执行，也进 Agent 的记忆。它请求许可时，Agent 可以直接执行命令的地方就直接允许；否则和 Agent 的其他请求放在一处，选项是它给的那几个，两分钟没有人答就拒绝。每次唤醒是单独的进程和会话，结束时它起的程序一起结束，也不留在你的历史里。同时最多执行 4 个（`agent.wakes_at_once`），多出来的排队。你的账号到了限额时，Agent 在重置之前或者你换模型之前不再重试，状态里写着重置的时刻；算作额外用量的会照实说明。任务里作为子 agent 启动的 `claude`、`codex` 命令行不再继承环境里的 API 密钥和宿主程序的名称。它要问用户的问题，会得到“没有到达任何参与者”的答复。

不兼容的变化：状态“模型不可用”没有了。
