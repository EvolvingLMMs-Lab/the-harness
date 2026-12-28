---
agent: patch
---
A judgment of a node in the behavior tree of the Agent cannot name the remaining quota together with signals or events any more, as it already could not name the clock or the time of day with them: the quota has a range of its own. Two nodes in a Selector, each with a threshold of its own, do the same. A node that has such a judgment stays as it is.
<!-- zh -->
Agent 行为树里节点的一个判断，不能再把剩余额度和信号、事件指名在一起，和时钟、一天中的时刻一样：额度有自己的范围。写成 Selector 下的两个节点，各有各的阈值，效果相同。已经有这种判断的节点保持原样。
