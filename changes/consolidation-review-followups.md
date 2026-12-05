---
core: patch
agent: patch
app: patch
---
Bundle review follow-ups from PRs #417, #418, and #419: align `_chat_of` shared-space detection for `kind="space"`, keep `Capabilities:` `end_turn_silent` parity across Native API and ACP sessions, deduplicate maintenance eviction and cursor constants with documented lock ordering and journal-level atomicity wording, unify Windows console suppression in `harness_app.shell`, and detach stdin (`DEVNULL`) for TUI `!cmd` shell runs.
<!-- zh -->
打包收口 PR #417、#418 与 #419 评审遗留小项：对齐 `_chat_of` 对 `kind="space"` 的共享空间判定，修复 Native API 与 ACP 在 `Capabilities:` 中 `end_turn_silent` 的一致性，收敛维护驱逐辅助逻辑与游标键常量并明确锁序及账本级原子性说明，统一 `harness_app.shell` 的 Windows 无黑框辅助函数，以及为 TUI `!cmd` 子进程显式断开标准输入（`DEVNULL`）。
