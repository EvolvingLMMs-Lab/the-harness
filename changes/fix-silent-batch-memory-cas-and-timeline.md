---
core: patch
agent: patch
external-agents: patch
---
Tool errors in a parallel batch are no longer swallowed by `end_turn_silent`, cross-scope memory writes no longer trigger false revision conflicts, transient host-tool errors report as failed instead of safety-refused, and background chat timelines keep paired action labels while preventing distant wakes from merging into multi-hour spans.
<!-- zh -->
并行工具调用批次中的错误不再被 `end_turn_silent` 静默吞掉，跨作用域写入同名记忆不再误报版本冲突，临时性的宿主工具报错会正确标记为失败而非安全拒绝，后台对话时间线保留完整的操作标签并防止间隔数小时的唤醒被合并为超长活动。
