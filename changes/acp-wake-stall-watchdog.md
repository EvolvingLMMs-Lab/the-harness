---
external-agents: patch
---
Cancel and terminate stalled external ACP wake processes when session open or prompt execution makes no progress, while pausing the silence timer during in-flight host tool calls and permission prompts and allowing a longer window for in-progress agent tools.
<!-- zh -->
当外部 ACP 唤醒进程在打开会话或执行提示期间长时间完全静默无进展时，自动取消并终止整个进程树以释放并发槽位；宿主工具调用和权限审批等待期间暂停计时，并为运行中的外部自有工具保留更长静默上限。
