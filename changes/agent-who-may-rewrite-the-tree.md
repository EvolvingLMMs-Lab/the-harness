---
agent: minor
---
The behavior tree of an agent can be changed by everybody the agent lets, not only by the agent. At first it lets all: every participant, and every object in its world, so also programs that it wrote or was given. The agent can stop any of them, all others at once, or a single participant, with the program `permit` of its tree. A frontend has a node added, changed or removed by an event for the App, `behavior_tree`, and is told the reason if the tree refuses it; `/api/agent/behavior_tree` says in `allowed` which of these the agent lets you do. In an agent from an earlier version this holds too, and whom it had refused by name stays refused.

What breaks: `permit` of the tree takes `permissions` and `participants`, as `permit` of the agent does, in place of `object`, `allowed` and `programs`.
<!-- zh -->
Agent 的行为树不再只有它自己能改，它允许的都能改。开始时谁都可以：所有参与者，和它的世界里的所有对象，所以它自己写的程序、别人给它的程序也可以。Agent 用行为树的程序 `permit` 可以不让其中一个改，可以一次不让所有别的对象，也可以只不让某一个参与者。界面用 App 的一个外部事件 `behavior_tree` 来增加、修改、移除节点，被拒绝时会拿到原因；`/api/agent/behavior_tree` 的 `allowed` 写着 agent 准许你做哪几样。旧版本的 agent 也是这样，它点名不让的仍然不让。

不兼容的变化：行为树的 `permit` 改用 `permissions` 和 `participants`，和 agent 自己的 `permit` 一样，不再用 `object`、`allowed` 和 `programs`。
