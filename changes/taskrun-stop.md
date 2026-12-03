---
core: patch
agent: patch
---
Stopping a chat right after sending a message, before the agent picks it up, no longer lets
the model answer it: the turn ends as stopped and the message stays in the conversation. A
turn that is closed or runs out of its model calls no longer returns the previous answer.
<!-- zh -->
发送消息后、智能体接手之前停止对话，模型不会再回答这条消息：这一轮以停止结束，消息仍保留在对话中。被关闭或用完模型调用次数的一轮，不再返回上一轮的回答。
