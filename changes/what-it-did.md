---
app: minor
agent: minor
core: minor
---

The workspace shows what the agent did. Before its answer there is a row with how long it took and how many files it read and changed and commands it ran; opened, it has every step in order, with failures in red and why, and each step opens to its output, what was read, or the files it changed. While the agent works the row is open and the last step turns; a row also says when the work was stopped, failed or was interrupted. A command is shown once, as a step.

The terminal chat prints each step as a line with what became of it, in one line for several reads one after the other, and says what goes on with how long it has taken. Ctrl+O has the arguments, the output, the time and the model of each step. Opening the conversation while an agent used a tool of its own no longer fails.

A step that failed says so in both, and why where that is certain, such as "File does not exist"; the error itself is in the raw record and in Ctrl+O. What a program does has one name on the page of the behavior tree and among the steps. A conversation with another agent in which nothing was said is no longer in the lists.
<!-- zh -->
工作区里能看到 Agent 做了什么。它的回答前面有一行：用时，读取、修改、执行各多少；点开是按先后排的每一步，失败的标红并写出原因，再点一步看输出、读到的内容或改了哪些文件。做事时这一行是展开的，最后一步在转；停止、失败、被打断时，这一行也会写明。同一条命令只作为一步出现一次。

终端聊天里每一步打印一行，跟着结果，连续的读取合成一行；正在做的一步写着已用时间。Ctrl+O 里有每一步的参数、输出、时间和模型。Agent 正在用它自带的工具时，打开对话不再出错。

失败的一步，两处都写明失败；原因确定的写出原因，如“文件不存在”；报错原文在“复制原始记录”和 Ctrl+O 里。同一个程序在行为树页和步骤里叫同一个名字。和别的 Agent 还没有说过话的对话，不再出现在列表里。
