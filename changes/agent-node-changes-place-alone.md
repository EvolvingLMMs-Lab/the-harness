---
agent: minor
---
A node of the behavior tree of an agent can be given another place without naming the others: the program `change` of the tree takes `before`, the path of the node beside it that it comes directly before from now on, or null for the last place. All other nodes stay, also those that came into the tree since it was read. With `children` a node that is not among them is still removed.
<!-- zh -->
Agent 行为树里的一个节点可以只换位置，不用列出别的节点：行为树的程序 `change` 多了一个参数 `before`，写同一层里它从此排在谁的前面（那个节点的路径），写 null 就是排到最后。别的节点都留着，读过树之后才有的也留着。用 `children` 时，没列到的节点仍然会被移除。
