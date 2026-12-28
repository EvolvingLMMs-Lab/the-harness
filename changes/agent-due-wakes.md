---
agent: patch
---
When the model of an agent asks you for a permission, that wake counts as one that changed something, whatever you answer and also if it is stopped or the host is closed while it waits. A document in a message that the agent reads out as text for its model does not count as a change by the model any more. So an agent learns more precisely when to wake its model.
<!-- zh -->
Agent 的模型向你请求许可时，这次唤醒现在算作改变了东西，不管你怎样回答，等待时被停下或主机被关闭也一样。消息里的文档由 agent 读成文字交给模型，不再算作模型造成的改变。这样 agent 能更准确地学会什么时候该唤醒模型。
