---
core: patch
agent: patch
---
Unified local permission mediation around a single first-principles Space Partition (`SpaceTable`: `workspace`, `folder`, `unconnected`, plus non-folder spaces), canonical `evaluate_policy(...)`, and monotonic lattice join (`combine_verdicts`: `refuse > approve > allow`), removing all ad-hoc personal-workspace special cases (`_targets_personal_workspace`, `_is_unconnected_path`, `_check_scope_write`). Shell target resolution now separates command executables and read-only URLs from write/delete targets, preventing false denials when invoking system binaries while autonomously refusing writes/deletes in unconnected directories (such as `%TEMP%`) with zero hanging approval cards. Also fixed structured `read_file`/`delete_file` effect classification in `approval.py`, fixed TUI approval prompt lookup for opaque `apr_` IDs in `src/harness/tui/chat.py`, and added exhaustive 36,288-state formal completeness verification tests.

<!-- zh -->
将本地权限仲裁统一为第一性原理的空间划分与权威模型（`SpaceTable`：`workspace`、`folder`、`unconnected` 及非目录空间）、单一纯函数策略 `evaluate_policy(...)` 与单调格聚合 `combine_verdicts`（`refuse > approve > allow`），彻底移除 `_targets_personal_workspace`、`_is_unconnected_path`、`_check_scope_write` 等所有个人空间特例判断。Shell 目标解析现严格区分命令可执行文件、只读 URL 与写/删目标路径：调用系统可执行文件（如浏览器）不会再误污染目标空间，同时自主模式下对未连接目录（如 `%TEMP%`）的写/删操作会直接客观拒绝而不再挂起审批卡片。此外修复了 `approval.py` 对 `read_file`/`delete_file` 工具的效果分类、修复了 TUI `chat.py` 对不透明 `apr_` 审批 ID 的弹窗匹配，并补齐覆盖全部 36,288 个策略状态的形式化完备性验证测试。
