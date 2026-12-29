---
agent: patch
---
The calendar shows a week at the end of year 9999 when an entry repeats. Before, the request failed with `OverflowError: date value out of range`, after an added entry was already saved.
<!-- zh -->
有重复日程时，日历也能显示 9999 年最后几天所在的一周。以前这样的请求会以 `OverflowError: date value out of range` 失败，而新增的日程已经保存。
