---
agent: patch
---
Behavior Tree event dispatch (`judge_tick`) and dry-run evolution preview now recognize `event` and `outcome` guards on ancestor composite nodes (`Selector`, `Sequence`, `Parallel`), so child leaves with fact or fallback guards execute instead of falling through to lower-priority catchers.
<!-- zh -->
行为树事件分发（`judge_tick`）与演进预览现会正确识别祖先组合节点（`Selector`、`Sequence`、`Parallel`）上的 `event`/`outcome` 守卫条件，使子叶子上的事实与兜底分支按预期执行，不再穿透到低优先级兜底节点。
