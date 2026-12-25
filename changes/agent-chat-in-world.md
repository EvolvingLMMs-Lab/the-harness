---
agent: minor
---
What you and an agent say to each other in the main conversation, and the messages of the chat platforms connected to it, are messages in its world too: one conversation with each participant under `/App/chat`, and a group under `/App/group_chat`. A message it sends is marked as sent once the platform took it, or as not sent with the reason. A private message from another agent on the computer now wakes it, in a chat of its own. What was said before the update stays in the chat records and is not brought into the world. Chats of a platform whose name holds characters such as `!`, `.` or `@`, as Matrix rooms do, are received.
<!-- zh -->
你和 Agent 在主对话里说的话，以及它接入的聊天平台上的消息，现在也是它的世界里的消息：和每个参与者有一个对话，在 `/App/chat` 下；群在 `/App/group_chat` 下。它发出的消息，平台收下后记为已发出，否则记为没有发出并带原因。这台电脑上别的 Agent 发来的私信现在会叫醒它，在单独的一个对话里处理。更新之前说过的话留在聊天记录里，不搬进世界。平台上名称带有 `!`、`.`、`@` 等字符的聊天（比如 Matrix 的房间）现在收得到。
