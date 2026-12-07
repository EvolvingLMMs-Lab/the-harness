---
agent: minor
external-agents: minor
---
Add Tier 2A ACP `session/request_permission` 0-LLM Behavior Tree action-stop guardrails (running strictly after L4 `refuse` and before owner approval cards, with host-bridge exemption and single-emission deduplication) and Tier 2B session-isolated, fail-open 0-LLM pre-tool hooks (`bt_hook.py`) across Claude Code, Codex CLI, Gemini CLI / Antigravity, and Cursor CLI without modifying user home configs or polluting repository `git status`.
<!-- zh -->
新增 Tier 2A ACP `session/request_permission` 零 LLM 行为树动作拦截守卫（严格在 L4 `refuse` 之后、人工审批卡之前执行，豁免 `harness-host` 桥接工具且避免重复记账），并为 Claude Code、Codex CLI、Gemini CLI / Antigravity 与 Cursor CLI 新增会话隔离、默认 fail-open、零输入改写与零提示词注入的 Tier 2B 零 LLM pre-tool hooks（`bt_hook.py`），不触碰用户主目录配置且保持仓库及 worktree 的 `git status` 洁净。
