---
agent: minor
app: minor
---

On the Messages page a reply to an agent shows what it is a reply to, as in a group, and a click goes there. Messages of an agent take reactions. What you have read in a group is kept by the host, so what is new and who mentioned you is the same in every window, and a private chat that was read in one window is read in the others; a request that waits for your answer no longer counts as an unread message. Files, stickers and code have their own menu items, a group names people by name, pictures can be rotated and are seen among all of the conversation, Ctrl+F searches the conversation or the calendar that is open, Ctrl+Up and Ctrl+Down go through the list, and the search finds groups by name. `POST /api/agent/say` and the `send` of `/api/agent/commons` take `reply_to` and `quote`, and `/api/agent/commons` has the action `opened`.

<!-- zh -->

消息页上，回复 agent 时带着被回复的那条，和群聊里一样，点它就到那里。agent 的消息可以用表情回应。群聊读到哪里由服务端记住，未读和谁 @ 了你在每个窗口里都一样，私聊在一个窗口里读过，在别的窗口里也是读过的；等你同意的请求不再算进未读数字。文件、贴纸和代码有自己的菜单项，群聊里 @ 的是名字，图片可以旋转，并且在整个对话的图片之间切换，Ctrl+F 搜索正打开的对话或日历，Ctrl+上、Ctrl+下 在列表里移动，搜索也找得到群名。`POST /api/agent/say` 和 `/api/agent/commons` 的 `send` 接受 `reply_to` 和 `quote`，`/api/agent/commons` 多了动作 `opened`。
