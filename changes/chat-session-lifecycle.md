---
agent: patch
app: patch
---

Fix conversation session lifecycle and sidebar state synchronization:

- Track chat `updated` explicitly on real conversation turn boundaries (`user`, `reply`, `approval`, alerts, external messages) instead of `events.jsonl` `mtime`, and switch `unread` to a strict whitelist so intermediate `task_step`/`action`/`model_*` events and background bookkeeping (`life`, `dreamed`, `agent.reset`, `reaction`, cross-chat approvals) no longer reorder sessions or trigger false unread badges on Main.
- Return `created` in `chats.listing()`, recalculate `updated` on `rewind`, and allow `new_chat` to atomically accept `model`/`effort`/`model_options` with rollback on failure.
- Switch desktop "New conversation" to a frontend draft state so sessions and git worktrees are only created when the first message is sent, hide legacy unstarted empty drafts, clear unread optimistically and prune deleted chats from navigation history, and collapse each project's sidebar list to 5 conversations with "Show more / Show less".

<!-- zh -->

修复对话 Session 生命周期与侧边栏状态同步问题：

- 将对话 `updated` 改为在 `meta.json` 中按真实对话边界事件（`user`、`reply`、`approval`、提醒与外部来信）显式维护，不再使用 `events.jsonl` 的文件 `mtime`；将 `unread` 改为白名单驱动，避免中间 `task_step`/`action`/`model_*` 步骤和后台记账事件（`life`、`dreamed`、`agent.reset`、`reaction`、跨对话抄送审批）引起列表跳动或主对话假未读与假时间戳。
- 在 `chats.listing()` 中补齐 `created` 字段使「创建时间」排序生效，`rewind` 回退时同步回算 `updated`，并让 `new_chat` 接口支持原子绑定 `model`/`effort`/`model_options`（失败自动回滚）。
- 桌面端「新对话」改为前端 Draft 延迟落盘，发出第一条消息时才创建会话与 Worktree，同时过滤侧边栏历史遗留的未开始空壳「新对话」；优化打开对话时的未读清零顺序与删除对话后的导航历史清理，并为项目对话列表增加默认前 5 条的「展开显示 / 收起显示」收折交互。
