---
core: patch
agent: patch
app: patch
---
Reverting a file of the agent's own folder in the changes panel now happens in the agent's world, by the programs of the files, and the agent is told of it. While the agent is paused or has no model the file is not reverted, and the app says so. Looking at the changes no longer writes git's index anew.

An agent whose personal space folder is not there any more, or whose settings were edited to name another folder, is not started over an empty folder: it says which folder is missing.
<!-- zh -->
在改动面板里撤销智能体自己文件夹中的文件，现在在它的世界里由文件自己的程序完成，智能体会得知这件事。智能体暂停或没有模型时不撤销，界面会说明。查看改动不再改写 git 的索引。

智能体的个人空间目录不在了，或者设置文件被改成了另一个文件夹时，不再换成空文件夹启动，而是说明哪个文件夹找不到。
