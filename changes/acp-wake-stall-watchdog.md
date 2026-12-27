---
external-agents: patch
---
Cancel and terminate stalled external ACP wake processes when session open, prompt execution (counting only forward-progress updates), or an in-flight host tool call / permission wait makes no progress, logging the stuck host operation name while allowing a longer window for in-progress agent tools.
<!-- zh -->
当外部 ACP 唤醒进程在打开会话、执行提示（仅按实质进展更新刷新计时）或在途宿主工具调用/权限等待期间长时间无进展时，记录卡住的宿主操作名并自动取消、终止整个进程树以释放并发槽位，同时为运行中的外部自有工具保留更长静默上限。
