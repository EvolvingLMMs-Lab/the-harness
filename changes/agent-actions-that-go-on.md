---
agent: patch
---
An action in the behavior tree of an agent that takes longer than a moment, such as reading a file as text, is done once, and then the next step of its Sequence follows. Before, it began again each time it was over and the next step was never done, and a short step before it was done again each second. If a node before it takes over or its condition does not hold any more, it is not waited for; its record in the memory says how it ended, also that it failed.
<!-- zh -->
Agent 行为树里耗时较长的动作（例如把文件读成文字）现在只做一次，做完后接着做 Sequence 的下一步。以前它一做完就从头再来，下一步一直轮不到，排在它前面的短动作也会每秒重做一次。前面的节点接手，或者它的条件不再成立时，就不再等它；记忆里的记录会写明它最后的结果，包括失败。
