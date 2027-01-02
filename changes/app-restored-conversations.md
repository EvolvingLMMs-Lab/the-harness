---
agent: patch
app: patch
core: patch
---
When you restore a backup in the app, the workspace conversations show the messages from the backup without a host restart, also in windows and `the-harness` chats that are already open. If the backup does not have the conversation that is open, the page says that it no longer exists. New messages stay after a host restart, also when you restore from the command line or Python while the app or a `the-harness` chat has the identity open. All of them must use the same data folder. Leave a chat started with `the-harness agent` before you restore: it does not follow the restore.
<!-- zh -->
在应用中恢复备份后，工作区里的对话会显示备份中的消息，无需重启主机，已打开的窗口和 `the-harness` 对话也会更新。如果打开的对话不在备份里，页面会提示该对话已不存在。之后新发的消息在重启主机后也会保留。应用或 `the-harness` 对话正打开着某个身份时，用命令行或 Python 恢复它也是如此。它们须使用同一个数据目录。用 `the-harness agent` 打开的对话不会跟随恢复，请在恢复前退出。
