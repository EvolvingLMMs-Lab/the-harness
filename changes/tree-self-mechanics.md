---
agent: minor
core: patch
app: patch
---
Add dedicated high-priority behavior tree dispatch for skill escalations (with busy/asleep preservation), route self-edited `folder.changed` events with unspoofable `own` provenance to the tree without waking the model by default, add `life__forget_skill` to cleanly retire obsolete skills, attach host-verified `verified_owner_message` provenance on local Commons room handoffs, and harden the personal action ledger (reject 0-tool self-claims, bind handoff completion to the handling room turn, preserve peer provenance and real state triggers, and bucket habit retention so polling habits never evict owner dialogue).
<!-- zh -->
为技能上报增加独立的 Behavior Tree 高优先级分发节点（并在忙碌/休眠时保底不丢），将智能体自身编辑产生的 `folder.changed` 事件（附带不可伪造的 `own` 来源标记）接入行为树且默认不唤醒模型，新增 `life__forget_skill` 工具以干净删除废弃技能，在本地 Commons 房间交接提供 `source_message_id` 时附加主机核验的 `verified_owner_message`，并加固个人行动账本（零工具自述不入账、递条仅由处理轮次标记已发、保留同伴消息来源与状态触发真因、高频习惯分桶不挤掉主人对话）。
