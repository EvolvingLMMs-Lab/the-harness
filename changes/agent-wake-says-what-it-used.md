---
agent: minor
external-agents: patch
core: patch
---
The record of each time the model of an agent was woken says how many tokens that used: what went in, how much of it was read from or written to the cache, what came out, and how much of the context window of the model was taken at last. An external agent says it itself; what is not known is left out. The route `steps` gives it for each piece of work, also while it goes on, and the route `memory` for each record.
<!-- zh -->
Agent 每次唤醒模型的记录里，写着这一次用了多少 token：输入多少，其中从缓存读取、写入缓存各多少，输出多少，以及最后占了模型上下文窗口的多少。外部 agent 的数由它自己报告；不知道的不写。接口 `steps` 给出每件工作的合计，进行中也有；接口 `memory` 给出每条记录的。
