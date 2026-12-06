---
core: minor
agent: minor
app: minor
---
Silent background checks are hidden by default in chat timelines and skipped during dialogue pagination (opt back into collapsed summaries via `general.background_activity`). Messages sent while the agent is busy now appear directly as inline unread bubbles in chronological order with interrupt, edit, and recall controls.
<!-- zh -->
聊天时间线默认隐藏无实质产出的后台观察记录，分页按真实对话条数切分（可在 `general.background_activity` 中切换回折叠显示）。智能体忙碌期间发送的新消息直接以未读气泡形式按时间顺序显示在当前回复下方，支持立即处理、编辑与撤回。
