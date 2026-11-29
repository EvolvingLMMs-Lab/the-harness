---
agent: patch
app: patch
---
Tool activity logs now omit redundant succeeded Python cell wrappers after structured tool calls, evaluate group status from the final substantive step rather than any earlier probe failure, use a compact single-line summary header, and update live timers and steps in-place without replaying entrance animations or flickering.
<!-- zh -->
工具执行记录不再在结构化工具调用后追加逆序的成功 Python 代码块包装行，整组状态改为仅看最终实质步骤是否失败（中途试错恢复不再整卡标红），精简为单行折叠摘要，并通过 DOM 原地计时与按 key 就地增量更新彻底消除刷新闪烁。
