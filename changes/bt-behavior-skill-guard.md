---
agent: patch
---

Prevent non-program instruction-only behaviors (`SKILL.md` without `program.py`) from being compiled, mounted, re-enabled, or repeatedly fired as 0-LLM Behavior Tree `do.skill` nodes:

- Add a shared `is_executable_skill_row()` predicate in `reactions.py` and populate `instructions_only` / `kind` consistently in `Learning.skills()`.
- Reject instruction-only behaviors in `Tree.evolve()` (`add`, `edit`, `enable`, `batch`, and `preview`) for both `own` and `owner` authorities, and exclude them from `_tree_error_hints()["valid_skills"]`.
- Filter `PolicyCompiler.distill()` Pattern 2 to executable program skills only and skip internal events (such as `turn.settled`) so manual behavior activations never auto-compile broken `auto_<behavior>_<place>` nodes.
- Immediately auto-demote pre-existing non-owner soft BT nodes on their first permanent missing-program refusal (`force_demote=True` in `Tree.counted()`), and proactively demote broken/archived/deleted skill nodes during `Tree.audit(skills=...)` and `Learning.dream()`.

<!-- zh -->

防止仅含说明文档、无 `program.py` 的行为技能被编译、挂载、重新启用或反复触发为 0-LLM 行为树 `do.skill` 节点：

- 在 `reactions.py` 新增共享判定 `is_executable_skill_row()`，并在 `Learning.skills()` 中一致填充 `instructions_only` 与 `kind` 字段。
- 在 `Tree.evolve()`（`add`、`edit`、`enable`、`batch` 及 `preview`）中对 `own` 与 `owner` 权限均拦截无 `program.py` 的行为技能，并从 `_tree_error_hints()["valid_skills"]` 中排除它们。
- 限制 `PolicyCompiler.distill()` Pattern 2 仅编译可执行程序技能并跳过内部事件（如 `turn.settled`），避免手动触发行为技能被误编译为失效的 `auto_<behavior>_<place>` 节点。
- 对历史遗留的失效 `do.skill` 软节点，在首次遇到缺失程序的永久拒绝时立即自动降级（`Tree.counted(..., force_demote=True)`），并在 `Tree.audit(skills=...)` 与 `Learning.dream()` 期间主动巡检降级失效/归档/已删除技能节点。
