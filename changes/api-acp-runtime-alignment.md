---
core: minor
agent: minor
---
Align API Ghost Bot and workspace runtime behavior with ACP while preserving four-layer asynchronous concurrency: default `embodiment="none"` to a 30s turn grace window, add explicit `python(background=true)` for immediate non-blocking Think-While-Act, gate embodied `after("e1")` pipelining and `reply_pace` coaching to `realtime_control` runs, enforce user-facing silence boundaries in shared prompts, and replace greedy JSON regex extraction in background learning review with `JSONDecoder.raw_decode()`.
