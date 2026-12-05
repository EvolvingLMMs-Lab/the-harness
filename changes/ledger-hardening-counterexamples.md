---
agent: patch
---
Hardens the personal action ledger against four edge cases: silent wakes with failed tool outcomes now record `failed` with host-verified error reasons instead of unverified model prose, room handoffs carry their handoff ID into the room seat and only complete when an outgoing room message explicitly references that ID or substantially delivers the handoff text (never on loose word overlap or shared `reply_to`), habit skill outputs are explicitly marked as unverified skill output data with visible `trigger_provenance`, and state-triggered habits collect satisfied ancestor conditions along the active Behavior Tree path instead of recording `state(always)`.
<!-- zh -->
加固个人行动账本的四项边界情况：静默唤醒中出现工具失败时按宿主真实失败原因记为 `failed` 而非采信模型自述；房间递条向房间席位传递递条编号，且仅在发言显式带递条编号或高保真包含递条原文时才标为完成（不因零星重合词或共享 `reply_to` 误销账）；习惯技能返回值显式标明为未核实技能输出并展示 `trigger_provenance`；由父节点状态门控的 `always` 叶子沿行为树路径收集真实满足的祖先条件，不再只记为 `state(always)`。
