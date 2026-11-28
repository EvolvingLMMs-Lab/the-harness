---
workspace: minor
core: patch
---
`read_file` now defaults to a 48KB window (up from 12KB), `read_output` defaults to 32KB, and `read_file` accepts 1-based inclusive `start_line` and `end_line` parameters across both local and SSH workspaces so large files can be sliced directly without sequential paging.
<!-- zh -->
`read_file` 默认读取窗口提升至 48KB（原 12KB），`read_output` 默认窗口提升至 32KB，并为本地与 SSH 工作区的 `read_file` 新增 1-based 闭区间 `start_line`/`end_line` 行号切片参数，大文件可直接按行号精准读取而无需从头翻页。
