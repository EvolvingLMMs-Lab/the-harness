---
agent: patch
app: patch
---
Editing one occurrence of a repeating calendar entry keeps the rest of the series: undoing a title change no longer drops the earlier occurrences, a new end applies to that occurrence's own start, and a start changed in the form leaves the end where the form shows it. A calendar request that is refused for its date range no longer saves the entry first, and a repeat value that is not text is refused like any other unknown one.
<!-- zh -->
编辑重复日程的某一次不再影响整个系列的其余部分：撤销标题修改不会丢掉更早的几次，新的结束时间按这一次自己的开始时间计算，在表单里只改开始时间时结束时间保持表单所示。因日期范围无效而被拒绝的日历请求不再先保存日程，非文本的重复值和其他未知值一样被拒绝。
