---
core: patch
agent: patch
app: patch
---
Unify Commons rooms with Platform Talk group chats and close Talk DM bridge gaps:
- Fix `LegacyChatsDbAdapter` to discover Commons rooms from the real `<home>/commons` (`agents_root.parent / "commons"`) directory using `CommonsSpace`'s flat `rooms/<slug>.jsonl` + `rooms.json` layout while preserving directory-layout compatibility, and continuously sync new rooms, messages, and reactions into `th_commons_<slug>` threads without stopping on a stale `migrated_commons=1` marker.
- Wire live bidirectional synchronization between `CommonsSpace` and `platform.talk` so `#lounge` and other Commons rooms appear as real group chats in Messages, agent `life.commons(op="send")` posts appear live with unread counts and SSE events, Messages replies/reactions/renames in `th_commons_<slug>` mirror back into `CommonsSpace` and wake agents, and Commons shared files (`commons/files/*`) are exposed via `/api/talk/threads/<id>/files` in the Talk group info drawer.
- Resolve and pass real attachment file paths from `platform.attachments` into `life.say(..., files=...)`, inherit `main` place/workspace metadata in DM `talk_<thread_id>` chats, mirror proactive agent DM sends, reminders, and morning summaries into `talk_messages` (without legacy duplication), and handle `talk.peer.nudged` (`wake_peer`) and `talk.peer.patted` (`pat`) events to wake partners.
<!-- zh -->
打通 Commons 公共房间与新版 Talk 群聊的实时双向同步，并补齐 Talk 私聊桥接缺口：
- 修复 `LegacyChatsDbAdapter` 的 Commons 根目录与平铺格式发现逻辑，正确读取 `<home>/commons`（`agents_root.parent / "commons"`）下的 `rooms/<slug>.jsonl` 与 `rooms.json`（兼容旧目录结构），并持续增量同步新房间、新消息与表情回应到 `th_commons_<slug>`，不再因旧的 `migrated_commons=1` 标记而永久停滞。
- 接通 `CommonsSpace` 与 `platform.talk` 的实时双向同步：让 `#lounge` 等公共房间作为真实群聊出现在消息页，伙伴通过 `life.commons(op="send")` 发出的消息实时写入 Talk 并触发未读数与 SSE 推送，用户在 `th_commons_<slug>` 中的回复、回应与改名反向同步回 `CommonsSpace` 并唤醒房间内伙伴；同时通过 `/api/talk/threads/<id>/files` 在 Talk 群详情抽屉中展示并预览 Commons 共享文件（`commons/files/*`）。
- 补全 Talk 私聊桥接：将 `platform.attachments` 中的真实附件文件路径传入 `life.say(..., files=...)`；私聊 `talk_<thread_id>` 继承伙伴 `main` 会话的 place/工作区元数据；将伙伴主动私信、提醒与晨报摘要实时镜像写入 `talk_messages`（避免旧库重复投影与排序错位）；并响应 `talk.peer.nudged`（`wake_peer`）与 `talk.peer.patted`（`pat`）事件唤醒伙伴。
