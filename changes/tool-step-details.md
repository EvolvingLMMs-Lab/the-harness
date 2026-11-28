---
core: minor
workspace: minor
agent: minor
app: minor
---
Tool steps now record and display structured details across the workspace worker, runtime traces, resident agent, Web UI, and TUI, including sanitized arguments, file read line ranges (with jump-to-line in the Web UI), bounded unified diffs on file writes, command outputs, live active step status, and wall-clock durations.
<!-- zh -->
工具执行步骤现已在 workspace worker、运行时 trace、常驻 agent、Web 端与终端 TUI 中全链路记录并展示结构化详情，包括脱敏后的调用参数、文件读取行号范围（Web 端支持点击跳转到对应行）、文件写入的有界 unified diff、命令输出、实时运行步骤状态以及执行耗时。
