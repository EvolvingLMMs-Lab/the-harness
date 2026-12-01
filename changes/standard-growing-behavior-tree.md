---
agent: minor
app: minor
---
Upgrade the agent's Behavior Tree to canonical Format 6 (`Selector`, `Sequence`, `Parallel`, decorators, `halt()` preemption, open action-space `context_assembly` working-context injection), move all cognitive timing triggers (`dreaming`, `quiet_review`, `active_idle`) onto editable Behavior Tree nodes with zero hidden timers, allow verified (`own_test`) skills to attach directly, and surface composite kinds, `inject` leaves, and editable cognitive nodes in the desktop Behavior Tree inspector.
<!-- zh -->
将智能体行为树升级为标准 Format 6（支持 `Selector`、`Sequence`、`Parallel`、修饰节点、`halt()` 抢占以及与行为空间正交的 `context_assembly` 动态上下文装配），移除隐藏认知定时器并将 `dreaming`、`quiet_review` 与 `active_idle` 显式表达为可编辑的行为树节点，允许通过自测的技能直接挂树生效，并在桌面端行为树界面中同步展示组合节点、`inject` 叶节点与可编辑认知节点。
