---
agent: minor
app: minor
---
Upgrade the agent's Behavior Tree to canonical Format 7 (`Selector`, `Sequence`, `Parallel`, decorators, `halt()` preemption, and minimal provider-driven `context_assembly` across all entries and open actions), remove hardcoded ownership priors and hidden cognitive timers (`dreaming`, `quiet_review`, `active_idle` live as editable tree nodes), add read-only `calendar(op="list")`, allow verified (`own_test`) skills to attach directly, and surface composite kinds, context providers, and editable nodes in the desktop Behavior Tree inspector.
<!-- zh -->
将智能体行为树升级为标准 Format 7（支持 `Selector`、`Sequence`、`Parallel`、修饰节点、`halt()` 抢占，以及覆盖全部认知入口与开放动作的最小树控 `context_assembly` 数据切片装配），移除硬编码归属先验与隐藏认知定时器（`dreaming`、`quiet_review` 与 `active_idle` 显式作为可编辑节点存在），新增只读 `calendar(op="list")`，允许通过自测的技能直接挂树生效，并在桌面端行为树界面中同步展示组合节点、上下文提供器与可编辑节点。
