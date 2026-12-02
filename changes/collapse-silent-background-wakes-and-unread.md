---
agent: patch
app: minor
core: patch
---

### English
- **Collapse consecutive silent background wakes (with tool steps) into one expandable row**: Both the desktop web feed (`chat.js`) and TUI (`src/harness/tui/agent.py`) now fold settled, error-free tool steps inside silent background wakes together with their `woken`/`done`/`event`/`reaction` records into a single compact `Background · N wakes · M steps · Xs` summary row (while keeping in-flight wakes, user turns, replies, approvals, and failed steps unfolded, and preserving full expandable step details and `data-seq` jump targets).
- **Keep non-message background activity out of Unread & "New messages" alerts**: Tightened `Chats._counts_as_unread()` so only genuine incoming message `event`s (`data.text` or `addressed=True`) and actionable alerts increment unread or bump `updated`, tracked `last_unread_seq` so trailing silent background records never prevent `Chats.opened(through=...)` from clearing unread, marked background learning errors `quiet=True`, and prevented silent background wakes from flipping the scrolled-up `.pg-latest` pill to "New messages".

### 中文
- **连续静默后台唤醒与步骤合并为单条可展开摘要**：桌面端（`chat.js`）与 TUI（`src/harness/tui/agent.py`）现将后台静默唤醒内的成功工具步骤与 `woken`/`done`/`event`/`reaction` 合并为一条紧凑摘要（如 `后台观察 · 6 次唤醒 · 9 步 · 14 秒`），避免交替刷屏；正在运行中的轮次、用户对话、产生回复/审批/报错或步骤失败的轮次不折叠，点击仍可展开查看完整步骤明细与 Timeline 跳转。
- **非消息后台活动不触发未读与“有新消息”提醒**：收敛后端 `Chats._counts_as_unread()` 仅对真正来信 `event` 与需处理提醒记未读、记录 `last_unread_seq` 防止尾随后台记录阻挡 `opened(through=...)` 清除已读、后台 learning 静默错误标记 `quiet=True`，并禁止静默后台唤醒把上滚时的 `.pg-latest` 浮标误点亮为「有新消息」。
