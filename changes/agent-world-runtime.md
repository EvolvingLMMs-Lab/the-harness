---
core: patch
agent: minor
---
Each agent now has a world of its own, with an App and the agent in it, that is open while the agent runs. The new tool `life.world` lists the objects there, moves the agent, calls their programs and waits for what becomes of it: opening a page, searching the web, executing a command in the work directory, planning an entry in the calendar. `GET /api/agent/world` shows it, and a backup contains it. Two agents can no longer have the same or overlapping work directories.
<!-- zh -->
每个 Agent 现在有一个自己的世界，里面是一个 App 和这个 Agent，在 Agent 运行时一直开着。新工具 `life.world` 可以列出里面的对象、移动、调用它们的程序，以及等一件事的结果：打开网页、搜索、在工作目录里执行命令、在日历里建日程。`GET /api/agent/world` 可以查看它，备份也包含它。两个 Agent 的工作目录不能再相同或互相包含。
