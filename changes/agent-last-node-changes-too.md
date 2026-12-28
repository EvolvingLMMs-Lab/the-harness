---
agent: patch
---
In the behavior tree of the Agent, a node that judges whatever came, as the last one that wakes the model does, now gets harder to trigger like every other node when it is not triggered for long or wakes the model for nothing, and easier when it is triggered. Until now it was triggered by everything whatever had happened. After several wakes at the same time for which the model was not due, a node gets about as hard to trigger as after as many one after another, and no more. A number given for a threshold that is easier than the easiest there is counts as the easiest.
<!-- zh -->
Agent 行为树里判断“不管来了什么”的节点，例如最后那个唤醒模型的节点，现在和别的节点一样：长时间没有触发，或者唤醒模型却没有事要做，就更难触发；触发了就更容易。以前不管发生过什么，来什么它都触发。几次唤醒同时进行而都没有事要做时，节点变难的程度和这几次先后进行时差不多，不再多。给阈值的数比最容易的还容易时，当作最容易的。
