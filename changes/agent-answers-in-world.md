---
core: minor
agent: minor
app: minor
external-agents: minor
qq: patch
---
The Agent of the world is what answers you now. Whatever comes in, from you, from another agent on the computer or from a chat platform, is an event of its world; the model executes only when the Agent is woken by it, and what it sends is a message of the world. The behavior tree, the memory, the persona files, the learned skills and the conversations from before are kept as files and are no longer read, and the main conversation begins empty. A world that exists goes on, with everything else in it as it was.

What breaks: nothing an agent does waits for approval any more, and slash commands or approval answers sent from a chat platform are ordinary messages. There is no pause for autonomous work only (`calendar pause` is gone): a pause stops the whole world, and what comes meanwhile is received when it goes on. Without a model, or with one whose own tools cannot be turned off, the agent is stopped in the same way and its state says so. When the quota is used up, the model does not execute and nothing is made up for later. `the-harness -p` always asks in the main conversation; `--model` and `-r` are refused with it. A calendar entry that comes due creates an object in the entry, which the agent notices. A QQ account open to everyone also sends to those who wrote to it.
<!-- zh -->
现在回答你的是世界里的 Agent。你、这台电脑上别的 Agent、聊天平台发来的一切，都是它的世界里的事件；只有 Agent 因此被唤醒时模型才执行，它发出的话是世界里的消息。以前的行为树、记忆、人设文件、学到的技能和对话都作为文件留着，不再读取，主对话从空开始。已有的世界接着用，里面其余的东西不变。

不兼容的变化：Agent 做事不再等批准；从聊天平台发来的斜杠命令和批准答复都是普通消息。不再有只暂停自主行动这一档（`calendar pause` 已删除）：暂停会停下整个世界，期间来的东西在恢复后收到。没有配置模型，或者模型自带的工具关不掉时，Agent 同样停住，状态里会写明。额度用完时模型不执行，之后也不补做。`the-harness -p` 总是在主对话里提问，不能再和 `--model`、`-r` 一起用。日历条目到点时会在条目里建一个对象，由 Agent 注意到。对所有人开放的 QQ 账号，也能给写过信的人发消息。
