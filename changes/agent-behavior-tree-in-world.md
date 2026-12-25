---
agent: minor
---
An Agent can be created in its world with a behavior tree, a blackboard and a memory that are objects of the world. What one change of the world has come to it, an event and the signals that arrive with it, causes one tick, which measures the blackboard anew and walks the tree; a node calls a program or wakes the model, and the model is given only what the node wrote and what its own calls returned. The app does not use this Agent yet. A program can wait for signals except those of one object and what it contains, can be executed once for all that one change brings, and can read why it is executed and how much of the model's quota remains.
<!-- zh -->
世界里可以创建一个带有行为树、黑板和记忆的 Agent，三者都是世界里的对象。世界的一次改动带到它这里的东西（事件和随之到达的信号）合起来引起一次 tick：重新测量黑板，再走一遍行为树；节点调用一段程序，或者唤醒模型，模型得到的只有节点写入的内容和它自己各次调用的返回。App 目前还没有使用这个 Agent。程序等待信号时可以排除一个对象及其包含的对象，可以对一次改动带来的全部东西只执行一次，也可以读到自己为什么被执行、模型的额度还剩多少。
