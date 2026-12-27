---
agent: patch
---
A call an agent makes while it is awake returns as soon as it is done. Before, the thread that made the call could be given everything else that was waiting to be handled, and returned only when nothing was left: with a long queue the agent got its result hours later, could not end its turn until then, and looked stuck with its processes idle.
<!-- zh -->
agent 醒着时发出的调用，做完就返回。此前发出调用的线程可能被拿去处理所有排着队的事件，排空才返回：队列长的时候，agent 要等几小时才拿到结果，这期间也结束不了这一轮，看上去像卡死，进程却是空等。
