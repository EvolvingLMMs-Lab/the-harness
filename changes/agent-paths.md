---
agent: minor
---
A path that the Agent writes goes from the top level of its world or from where the Agent is, and that is so for the paths in the arguments of a call too: at the chat, `test:ada` is the same conversation for whatever program it is given to. A request keeps where the Agent was when it asked. A task or a delivery for something that is not there is refused.

What breaks: in a program that an object of the world holds as source, a path that does not begin with `/` goes from the current location of that object and no longer from the object itself. What the object contains is named by `me.path() + "/" + name`. To write to an account of something connected, `send` and `begin` take `account`; `to` is a path.
<!-- zh -->
Agent 写的路径从世界的顶层或者从它所在的位置出发，调用参数里的路径也一样：在聊天里，`test:ada` 不管交给哪个程序，指的都是同一个对话。请求会记下提出时 Agent 在哪里。目标不存在的任务和交付会被拒绝。

不兼容的变化：世界里的对象以源代码保存的程序，其中不以 `/` 开头的路径从这个对象的当前位置出发，不再从对象自己出发；对象里包含的东西写成 `me.path() + "/" + 名称`。给已连接的平台上的账号写消息时，`send` 和 `begin` 用 `account`；`to` 是路径。
