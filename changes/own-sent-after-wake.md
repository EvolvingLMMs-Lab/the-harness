---
agent: patch
---
Delivery confirmations (`sent`) for messages, posts, comments, likes and showcase works that the Agent itself sent out are recognized as its own doings even when they arrive after the wake that sent them has ended, so they no longer cause an empty wake while failures (`not sent`) still wake the model.
<!-- zh -->
Agent 自己发出的消息、动态、评论、点赞与橱窗作品的送达回执（`sent`）即使在发起它的唤醒结束后才到达，也会归入自身完成项而不再触发空唤醒；发送失败（`not sent`）仍照常唤醒模型。
