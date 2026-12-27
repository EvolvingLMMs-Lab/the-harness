---
agent: patch
---
Ticks and concluding wakes scan new execution records incrementally instead of re-reading every execution since the oldest active wake on each tick, skip call scans for queued wakes that have not begun, and read memory, blackboard, and behavior-tree state for wake contexts without creating nested savepoints.
<!-- zh -->
每个时间步与唤醒收尾改为增量扫描新增执行记录，不再在每一拍从最早未结束唤醒重扫全部历史记录；尚未开始执行的排队唤醒直接跳过调用扫描；唤醒上下文准备与记忆检索在读取记忆、黑板和行为树时不再创建嵌套保存点。
