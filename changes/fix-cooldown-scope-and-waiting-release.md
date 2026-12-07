---
agent: patch
---
Scope Behavior Tree event cooldown keys per conversation/chat/room (`place:chat:kind`, with `data.chat`/`data.room` fallback) so cooldowns in one Commons room or channel thread never suppress unrelated rooms, and record explicit BT cooldown expiry deadlines (`TickResult.next_cooldown_at`) so `Life._tick()` automatically re-routes cooldown-suppressed `waiting[chat]` events once the cooldown elapses without stranding them.
<!-- zh -->
将行为树事件冷却键按会话/房间隔离（`place:chat:kind`，无 `chat` 时回退到 `data.chat`/`data.room`），避免一个 Commons 房间或频道会话的冷却误伤其他房间；同时通过 `TickResult.next_cooldown_at` 记录行为树节点的冷却到期时间，使 `Life._tick()` 在冷却结束后自动重投被冷却暂缓的 `waiting[chat]` 事件，不再永久搁浅。
