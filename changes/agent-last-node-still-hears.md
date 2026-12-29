---
agent: patch
---
The last node of an agent's behavior tree, which wakes the model for what no other node handles, is triggered by whatever is new, however long nothing came before. A change of the tree after which it would not be is refused. In an agent whose last node had become too hard to trigger, that node begins anew at the first start after the update.
<!-- zh -->
Agent 行为树的最后一个节点在没有别的节点处理时唤醒模型。现在不管之前多久没有东西来，来了新的它都会触发。会让它接不住的改写会被拒绝。已有的 agent 里，这个节点如果已经难到触发不了，更新之后第一次启动时重新开始。
