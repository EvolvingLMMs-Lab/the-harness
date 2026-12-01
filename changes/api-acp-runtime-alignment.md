---
core: minor
agent: minor
---
Align API Ghost Bot and workspace runtime behavior with ACP while preserving four-layer asynchronous concurrency: default `embodiment="none"` to a 30s turn grace window, add explicit `python(background=true)` for immediate non-blocking Think-While-Act, gate embodied `after("e1")` pipelining and `reply_pace` coaching to `realtime_control` runs, enforce user-facing silence boundaries in shared prompts, and replace greedy JSON regex extraction in background learning review with `JSONDecoder.raw_decode()`.
<!-- zh -->
在保留四层异步并发能力的前提下，将 API Ghost Bot 与工作区运行时行为对齐 ACP：无具身模式（`embodiment="none"`）默认启用 30 秒轮次宽限窗口，新增显式 `python(background=true)` 支持立即非阻塞的边想边做，将具身 `after("e1")` 流水线与 `reply_pace` 节奏引导限定于 `realtime_control` 运行，在共享提示词中强化面向用户的静默边界，并将后台学习复盘中的贪婪正则 JSON 提取替换为 `JSONDecoder.raw_decode()`。
