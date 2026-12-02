---
agent: minor
app: minor
---
Upgrade the agent's Behavior Tree to canonical Format 8: a single-root Standard Behavior Tree (`root`, `Parallel[collect]`) with uniform node structural equivalence (`invariant: hard|soft`, abolishing `learned_*` slots, adding in-place `op="wrap"` and `after=` positioning) backed by a real native Git repository (`<identity>/tree/.git/`) with one-file-per-node conflict-free merging, externalized runtime telemetry (`tree-stats.json`), and an Invariant Gate across all branch/merge/rebase/cherry-pick/revert/pull operations. Also adds read-only `calendar(op="list")`, allows verified (`own_test`) skills to attach directly, and surfaces the single-root tree and Git branch switcher in the desktop Behavior Tree view.
<!-- zh -->
将智能体行为树升级为标准 Format 8：单一根节点（`root`，`Parallel[collect]`）标准行为树与全节点结构等价（仅以 `invariant: hard|soft` 区分，取消 `learned_*` 隔离槽，新增原地 `op="wrap"` 包裹分裂与 `after=` 定位），底层直接由原生 Git 仓库（`<identity>/tree/.git/`）以单节点单文件无冲突方式管理分支与合并，并将运行统计外置至 `tree-stats.json`，在所有 checkout/merge/rebase/cherry-pick/revert/pull 上强制执行不变式门控。同时新增只读 `calendar(op="list")`，允许自测通过的技能直接挂树生效，并在桌面端行为树界面展示单根结构与 Git 分支切换。
