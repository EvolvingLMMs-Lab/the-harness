---
core: minor
agent: minor
app: minor
computer: minor
workspace: minor
---
Removed arbitrary hardcoded interactive caps in favor of first-principles bounds: `limits.max_steps`, `limits.max_minutes`, `approvals.timeout_minutes`, `computer.workspaces`, and `computer.chromes` now default to `0` (unlimited / scale-on-demand in interactive sessions); live user terminals are no longer killed after 30 minutes idle or capped at 12 sessions; silent UI/backend truncations on Git branches, worktrees, timeline lanes, model catalog options, and directory listings are lifted; and inline image/attachment caps share `chats.ATTACHMENT_BYTES`.
<!-- zh -->
基于第一性原理移除多处拍脑袋硬上限：交互式会话中的 `limits.max_steps`、`limits.max_minutes`、`approvals.timeout_minutes`、`computer.workspaces` 与 `computer.chromes` 默认改为 `0`（不限 / 按需扩展）；不再于空闲 30 分钟后静默杀掉活跃内置终端或硬限制 12 个终端；解除 Git 分支、Worktree、时间线泳道、模型目录与目录树的静默截断，并将内联图片与附件大小上限统一为 `chats.ATTACHMENT_BYTES`。
