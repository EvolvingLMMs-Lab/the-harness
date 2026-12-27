---
agent: minor
app: minor
---
What an agent wears is part of it in its world: each accessory is an object that the Agent contains, such as `/Agent/round`. The agent puts one on with its program `wear`, also an object it was given, and takes one off with `take_off`, and its picture is drawn with what it wears then. What you change under Accessories reaches it as an event; while the agent is paused, that waits. The accessories an agent had so far become such objects when it is opened for the first time.

What breaks: `iris_mounts`, `mount_asset`, `unmount_asset_id` and `clear_mounts` are no longer accepted for an avatar, nor `iris_mounts` for a new agent; `accessories` takes their place.
<!-- zh -->
Agent 戴的配饰是它在世界里的组成部分：每件配饰是 Agent 包含的一个对象，比如 `/Agent/round`。Agent 用自己的程序 `wear` 戴上一件（别人给它的对象也可以），用 `take_off` 摘下，头像按它此刻戴着的画。你在“配饰”里做的改动作为一个事件送到它那里；它暂停时，改动等它继续后生效。Agent 原有的配饰在它第一次打开时变成这样的对象。

不兼容的变化：头像接口不再接受 `iris_mounts`、`mount_asset`、`unmount_asset_id` 和 `clear_mounts`，新建 Agent 时也不再接受 `iris_mounts`，改用 `accessories`。
