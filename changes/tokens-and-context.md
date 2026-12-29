---
core: minor
app: minor
---
The workspace and the terminal chat show how many tokens a piece of work used, beside how long it took ("Worked for 36s · 12.4k tokens"), and while it goes on as far as its model says so. Open the work, or press Ctrl+O in the terminal chat, for the input, how much of it was cached, the output, and the context of its last model call. Below the input box is how full the context was last ("Last context 38%"); in the terminal chat it is in the status line, where it is the first to go when there is no room. What a model does not report is not shown.

The terminal chat now ends each piece of work that did something with this line, not only one that failed or was stopped. What does not fit the width of the terminal goes on under the text of its line.
<!-- zh -->
工作区和终端聊天显示一件工作用了多少 token，写在用时旁边（“用时 36 秒 · 12.4k token”）；模型边做边报时，进行中也会增加。点开这件工作，或者在终端聊天里按 Ctrl+O，可以看到输入、其中缓存、输出，以及最后一次上下文。输入框下面是上次上下文的占比（“上次上下文 38%”）；终端聊天放在状态行，放不下时先去掉它。模型没有报的不显示。

终端聊天现在在每件做过事的工作后面都写这一行，不再只在失败或停止时写。终端放不下的一行，折行后对齐到这一行的文字下面。
