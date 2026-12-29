---
agent: minor
---
Where a new node of the behavior tree of an agent is to be can be said by the node that it comes before: the program `add` of the tree takes `before` as `change` does, the path of that node, or null for the last place. So it is where it was meant to be also if there are more or fewer nodes by then, as when the change waited for a stopped agent. A `position` can be given as before, but not both.
<!-- zh -->
给 Agent 的行为树新增节点时，可以写明它排在谁的前面：行为树的程序 `add` 和 `change` 一样收 `before`，写那个节点的路径，写 null 就是排到最后。所以节点数中途变了也不会放错，比如 Agent 停着、改动在等的时候。`position` 照旧能用，两个不能一起写。
