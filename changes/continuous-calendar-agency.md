---
agent: minor
---
- Enable continuous open-slot autonomous agency driven directly by calendar occupancy (`calendar_active_block`, `upcoming_blocks_today`, `free_slot_minutes`) without artificial 30-minute idle or 2-hour cooldown locks; agents stay active whenever they have open time, remaining quota, and no sleep rule.
- Prioritize scheduled `calendar.due` and `intention.due` triggers ahead of open-slot wakes in `Life._tick()`, add calendar block `outcome` update & automatic execution writeback, extend hourly `pace_ok` and sleep enforcement to `daily_calls`, and clarify `end_turn_silent` / `<done>` as ending without messaging the chat (orthogonal to doing silent work).

---
- 启用基于日历空档事实（`calendar_active_block`、`upcoming_blocks_today`、`free_slot_minutes`）的持续自主运行，移除人为的 30 分钟空闲与 2 小时冷却锁；只要未触发休眠规则且仍有额度，智能体会持续推进自己的时间轴。
- 在 `Life._tick()` 中确保已到点的日程块与意图优先于空档唤醒，支持日历块 `outcome` 更新与执行后自动回写，将按小时平滑节流与用尽休眠同步覆盖 `daily_calls`，并明确 `end_turn_silent` / `<done>` 仅表示本轮不向对话发消息（与静默做事正交）。
