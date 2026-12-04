---
core: patch
agent: patch
---
Executable skills admitted via `learn_skill` (inline `code` or `script_path`) and `approve` now pass the kernel `stage_entries` loader gate before admission, TaskRun startup isolates failing learned entries instead of disabling all learned skills, and quiet learning review / dreaming proactively compress or split entries around the 2,000-character memory limit.
<!-- zh -->
通过 `learn_skill`（内联 `code` 或 `script_path`）与 `approve` 准入的可执行技能现在会在落库前通过内核 `stage_entries` 加载门禁；TaskRun 启动加载会按条目隔离异常学习技能而非静默禁用全部已学技能；静默复盘与做梦整理会在触发或接近 2,000 字符上限时主动压缩或拆分记忆并重试。
