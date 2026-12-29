---
agent: minor
core: minor
discord: patch
telegram: patch
feishu: patch
slack: patch
matrix: patch
dingtalk: patch
github: patch
email: patch
qq: patch
watch: patch
---
Who made something in the world of an agent has one name everywhere: a message, a post, a comment, a work, a calendar entry, a subscription and a task all say it as `by`. The objects an agent has are changed to this when it is opened for the first time.

A connection that cannot be made the first time says why, for every platform in the same way. What an agent missed of moments, the showcase, tasks and groups comes in one at a time, so a message that arrives meanwhile does not wait for all of it. After an update the files of earlier messages are there at once, and the agent is not woken for them.

What breaks: `sender`, `publisher`, `commenter` and `creator` are no longer in what `read` gives, and a moment has who made it as `by` too; a program that an agent wrote for itself and that uses one of these has to use `by`. For a space in Python, `harness.sdk.space_online` tells whether its account is online.
<!-- zh -->
Agent 的世界里，“是谁做的”到处都用同一个名字：消息、朋友圈、评论、作品、日历条目、订阅和任务都写作 `by`。Agent 已有的对象在它第一次打开时改成这样。

第一次就连不上的连接会说明原因，每个平台都一样。Agent 错过的朋友圈、作品、任务和群消息一件一件地进来，这期间到的消息不用等它们全部进完。更新之后，以前消息里的文件立刻就在，不会为此叫醒 Agent。

不兼容的变化：`read` 的结果里不再有 `sender`、`publisher`、`commenter` 和 `creator`，朋友圈的作者也写作 `by`；Agent 自己写的程序如果用到其中之一，要改用 `by`。用 Python 写的 space 可以用 `harness.sdk.space_online` 上报账号是否在线。
