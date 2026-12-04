---
agent: patch
---
Report truthful `owner_message_protected` alongside `direct_owner_message_protected` and `owner_events_in_sample` in `preview_evolve`, and preserve all owner-affected changes ahead of non-owner samples without truncation.
<!-- zh -->
在 `preview_evolve` 中区分并如实报告 `owner_message_protected` 与 `direct_owner_message_protected`，补充回放样本中的主人事件总数 `owner_events_in_sample`，并将所有受影响的主人事件置顶且完整保留在 `changes` 中，不再被非主人样本截断。
