---
core: patch
agent: minor
external-agents: minor
app: minor
---

Align chat activity, chronological thinking segments, and ACP tool logs with mature coding-agent UX across GUI, TUI, and Trajectory timeline.

- Normalize vendor/ACP tool inputs (`CommandLine`, `TargetFile`, `AbsolutePath`, `locations`, `title`) and outputs (`exitCode`, `stdout`/`stderr`) across `sanitize_skill_args`, `summarize_skill_result`, and `AcpConversationRun`, and emit `span_update` when late `tool_call_update` payloads enrich running tools — eliminating blank `"运行 Run"` / `"Run Run"` steps.
- Segment thinking chronologically (`thought_segment` → `task_step(kind="thought")`) before tool calls in both `AcpConversationRun` and `TaskRun`, and enforce a single-active-phase state machine across `Session`, `Life`, GUI (`chat.js`/`thread.js`), and TUI (`tui/agent.py`) so thinking and tool execution never dual-spin or invert order.

<!-- zh -->

对齐成熟编码 Agent 产品的对话活动日志、按时间顺序穿插的思考块以及 ACP 工具参数展示（覆盖桌面端 GUI、终端 TUI 与执行轨迹面板）。

- 在 `sanitize_skill_args`、`summarize_skill_result` 与 `AcpConversationRun` 中统一规范 ACP/厂商工具输入（`CommandLine`、`TargetFile`、`AbsolutePath`、`locations`、`title`）与输出（`exitCode`、`stdout`/`stderr`），并在后续 `tool_call_update` 补充参数时通过 `span_update` 实时刷新运行中步骤，彻底消除空白的“运行 Run”/“Run Run”。
- 在 `AcpConversationRun` 与 `TaskRun` 中按真实时间顺序在工具调用前切分并归档思考段（`thought_segment` → `task_step(kind="thought")`），并在 `Session`、`Life`、GUI 与 TUI 中强制单一活跃阶段状态机，杜绝工具步骤与“思考中”双转圈及思考日志倒挂在底部的问题。
