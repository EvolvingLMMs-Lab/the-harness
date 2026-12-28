---
agent: minor
core: patch
---
What an agent did about something, it does again by itself when the same comes again, without waking its model. If the model changed something by calling programs, the same calls are made again in the same order; if it changed nothing, nothing is done. The model is woken only for what nothing else in the behavior tree handles: something new, such as the next message, or when one of those calls fails. When a model was cut off or stopped, or changed something by tools of its own, the same wakes it the next time too. In an agent you already have, what it had learned to wake the model for is taken out once when it starts; what the model itself added stays.
<!-- zh -->
agent 对一件事做过什么，同样的事再来时就由它自己再做一遍，不再唤醒模型。模型调用程序改变过东西的，按原来的次序再调用一遍；什么都没有改变的，就什么也不做。只有行为树里没有别的节点处理的事才唤醒模型：新的事，例如下一条消息；或者其中一个调用失败了。模型中途断开、被停下，或者用自带的工具改变了东西的，下次同样的事仍会唤醒它。已有的 agent 在启动时会改正一次，去掉以前学到的、用来唤醒模型的那些；模型自己加的留着。
