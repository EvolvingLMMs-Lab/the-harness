---
agent: patch
---
- Add the soft, evolvable `action_before_reply` Behavior Tree seed node on `agent/ghost-bot` (keeping `t_min` minimal and suppressing injection in shared spaces) and clarify in `Session._native_agent_prompt()` that a plain-text reply ends the turn, preventing empty-promise replies that end without acting or scheduling via `life__intend(in_minutes=0)` / `life__calendar`.

---
- 在 `agent/ghost-bot` 分支新增可演化的 `action_before_reply` 行为树 `soft` 种子节点（保持 `t_min` 精简且在多人共享空间不注入），并在 `Session._native_agent_prompt()` 中补齐“纯文本回复会立即结束当前回合”的说明，避免智能体只口头承诺马上处理却既未行动也未通过 `life__intend(in_minutes=0)` / `life__calendar` 排程就结束回合。
