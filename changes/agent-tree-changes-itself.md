---
agent: minor
---
The behavior tree of the Agent in its world changes by itself. The thresholds of a node get easier to hold with each trigger and harder with the time that passes, and those of the node that woke the model also by whether the model was due to be woken. At the end of a wake in which the model executed, however it ended, the situation grows into a node, unless another node handles it. The condition of a node covers every recorded situation it holds for; when these have different results it is determined anew: a threshold is moved, a judgment is added, or the node is split. Every trigger is a record in the memory, with the situation and the result. The app does not use this Agent yet.
<!-- zh -->
世界里 Agent 的行为树会自己变化。节点每被触发一次，它的阈值就更容易成立一点，时间经过则更难成立；唤醒模型的那个节点还随这次唤醒是否应当而调整。模型运行过的唤醒不论怎样结束，这次的情形都生长为一个节点，除非已有节点处理它。一个节点的条件覆盖所有使它成立的已记录情形；其中出现不同的结果时，条件重新确定：移动一个阈值，加一个判断，或者把节点拆分。每次触发都是记忆里的一条记录，写着情形和结果。App 目前还没有使用这个 Agent。
