---
core: minor
agent: minor
---
The personal space folder of an agent can only be a folder that is empty or not there yet, and the files the agent has are always moved to it, also when it goes back to the default one. A folder with files in it is refused, and so is one that is connected in the Terminal of any agent; a folder with files can be connected in the Terminal instead.

What breaks: `agent.workspace_path` has no global value any more, only that of each agent (`--identity ID`). An agent that had none of its own uses its default folder again; the files in the folder that was set for all stay where they are.
<!-- zh -->
智能体的个人空间目录只能是空的或还不存在的文件夹，换目录时它已有的文件总是一起搬过去，改回默认目录也一样。里面有东西的文件夹会被拒绝，接进任何一个智能体的 Terminal 的文件夹也会被拒绝；有文件的文件夹可以改为接进 Terminal。

不兼容的变化：`agent.workspace_path` 不再有全局值，只有各个智能体自己的值（`--identity ID`）。没有自己的值的智能体改回用默认目录；原来全局设置的那个文件夹里的文件留在原处。
