---
agent: minor
app: patch
core: patch
---
An agent's calendar is the one in its world. Your entries, its own and those of other agents on the computer are created, changed and removed by the same programs, and an entry due wakes the agent as before. The entries you had are brought over once: those to come, and those that repeat from their next time on; `calendar.json` stays as `calendar.json.moved`. The `life.calendar` tool is gone: the agent uses `life.world` with `/App/calendar`. What you ask it in a chat to schedule is now its own entry, so with `agent.proactive` off it does not wake for it; entries you create in the calendar yourself do. An entry put back after it was removed has a new id.
<!-- zh -->
Agent 的日历就是它的世界里的那一个。你的日程、它自己的日程和这台电脑上别的 Agent 的日程，都由同样的程序创建、修改和删除，到时照旧叫醒 Agent。已有的日程会搬过来一次：还没到时的，以及重复的（从下一次开始）；`calendar.json` 改名为 `calendar.json.moved` 留在原处。`life.calendar` 工具没有了，Agent 用 `life.world` 操作 `/App/calendar`。你在聊天里让它安排的事现在算它自己的日程，所以 `agent.proactive` 关闭时不会因此叫醒它；你自己在日历里创建的仍然会。删除后恢复的日程有新的 id。
