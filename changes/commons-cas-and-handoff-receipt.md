---
agent: patch
app: patch
---
Require non-empty `expected_sha` when overwriting an existing Commons shared file (`append=false`), returning a structured `conflict` (`reason="expected_sha_required"` or `"sha_mismatch"`) without modifying the file while preserving brand-new file creation and atomic `append=true`; pass `expected_sha` when saving Commons files in the desktop app; and clarify shared-room `life__intend(op="add")` handoff receipts (`status="queued_for_personal_review"`, `stored_status="incubating"`, clear `message`, `untrusted_source=true`, `chat="main"`).

<!-- zh -->
覆盖已存在的 Commons 共享文件（`append=false`）时强制要求匹配当前文件的 `expected_sha`，缺失或失配时返回结构化 `conflict`（`reason="expected_sha_required"` 或 `"sha_mismatch"`）并保持原文件不被覆盖，同时保留新建文件与 `append=true` 原子追加；桌面端保存 Commons 共享文件时自动携带 `expected_sha` 并处理冲突回执；并将共享房间 `life__intend(op="add")` 交接回执明确为 `status="queued_for_personal_review"`、`stored_status="incubating"` 及清晰的 `message`（持久化记录保持 `incubating` 兼容）。
