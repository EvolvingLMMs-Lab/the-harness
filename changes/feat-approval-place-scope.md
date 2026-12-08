---
agent: minor
app: minor
core: minor
---

Add an "Allow for this place" (`本场所始终允许`) approval option across the safety layer, agent approvals, Desktop GUI, and Terminal TUI. Approving an out-of-bounds effect (`send`, `publish`, `pay`, `delete`, `irreversible`) for a place persists an owner-signed place norm (`Norm_t(e)`), unblocks sibling waiting approvals across sub-windows/worktrees in that place, applies to subsequent autonomous and `auto`-mode owner turns across restarts, and fails closed for `credentials`, `login`, `plan`/`ask` modes, and other places.
