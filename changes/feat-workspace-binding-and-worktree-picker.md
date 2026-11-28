---
agent: minor
app: minor
core: minor
---
Enforce immutable workspace binding once a conversation has started (aligned with Codex, Claude Code, and Antigravity), and add a direct Local / Worktree / branch & existing-worktree picker to the composer footer with safe unmanaged-worktree protection and worktree lifecycle actions.
<!-- zh -->
对齐 Codex、Claude Code 与 Antigravity 的单空间绑定原则：对话一旦开始即锁定工作空间（前后端双重禁止中途切换文件夹），并在输入框底部新增直观的 `本地 / Worktree` 及分支/已有 Worktree 选择器，支持基于指定分支新建隔离 Worktree、安全绑定已有 Worktree（绝不误删）以及在底部直接合并/丢弃托管 Worktree。
