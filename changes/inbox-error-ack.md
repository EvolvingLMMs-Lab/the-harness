---
agent: patch
app: patch
---

Clear acknowledged `last_error` alerts when opening a chat (`Chats.opened`), rewinding a turn (`Chats.rewind`), returning to a visible window, or choosing "Mark All as Read", and stop double-counting chats that have both `unread` and `last_error` in the Priority Inbox badge so failed conversations no longer stay stuck lit after being viewed.

<!-- zh -->

在打开对话（`Chats.opened`）、回退消息（`Chats.rewind`）、窗口重新可见或点击「全部标为已读」时同步清除已查看的 `last_error` 失败提醒，并修复同时存在未读与失败状态的对话在收件箱角标中被重复计数的问题，避免已读的失败对话一直滞留在优先事项中并持续点亮未读蓝点。
