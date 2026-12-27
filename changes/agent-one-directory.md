---
core: minor
agent: minor
app: minor
---
The work directory of an agent is the directory of its world: `agents/<id>/world/`. Its files are there, and in `.harness-world/` its conversations, memory and calendar. When an agent is created another folder can be chosen, in the app, with `the-harness agent new --work-directory FOLDER` or `Agent.new(work_directory=...)`: one that is empty or not there yet, that is no other agent's and is not connected in a Terminal. It cannot be changed afterwards, and the Profile page shows it. A backup has the files of the agent wherever they are. If the folder that was chosen is not there, the agent is not started, and says which one is missing.

What breaks: there is no setting `agent.workspace_path` any more. The files of an agent that has one are copied from that folder into its world when it starts the first time; the folder stays as it is and is not the agent's any more. Connect it as a workspace if the agent is to go on working in it.
<!-- zh -->
智能体的工作目录就是它的世界的目录：`agents/<id>/world/`。它的文件在这里，对话、记忆和日历在其中的 `.harness-world/` 里。新建智能体时可以选别的文件夹，在应用里，或者用 `the-harness agent new --work-directory 文件夹`、`Agent.new(work_directory=...)`：须是空的或还不存在的，不是别的智能体的，也没有接进任何 Terminal。选定后不能改，概览页显示它。备份总是带着智能体的文件，不管它们在哪里。选定的文件夹不在时，智能体不启动，并说明缺了哪一个。

不兼容的变化：设置项 `agent.workspace_path` 没有了。设过它的智能体第一次启动时，文件从那个文件夹复制进它的世界；那个文件夹保持原样，不再属于这个智能体。想让智能体继续在那里做事，把它接成工作区。
