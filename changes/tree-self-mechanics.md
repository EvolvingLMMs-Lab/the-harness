---
agent: minor
core: patch
app: patch
---
Add dedicated high-priority behavior tree dispatch for skill escalations, route self-edited `folder.changed` events with unspoofable `own` provenance to the tree without waking the model by default, add `life__forget_skill` to cleanly retire obsolete skills, and attach host-verified `verified_owner_message` provenance when local Commons room handoffs supply a valid `source_message_id`.
<!-- zh -->
为技能上报增加独立的 Behavior Tree 高优先级分发节点，将智能体自身编辑产生的 `folder.changed` 事件（附带不可伪造的 `own` 来源标记）接入行为树且默认不唤醒模型，新增 `life__forget_skill` 工具以干净删除/退役废弃技能，并在本地 Commons 房间交接提供 `source_message_id` 时附加主机核验的 `verified_owner_message` 来源信息。
