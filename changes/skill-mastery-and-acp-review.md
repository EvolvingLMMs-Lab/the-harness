---
agent: minor
---
Exposed `life__learn_skill` and `life__run_skill` directly to both API and ACP agents so an autonomous agent can author self-tested skills, execute them to accumulate proficiency, and organically compile recurring skill executions into zero-LLM Behavior Tree nodes (with `event.data` keyword binding, folder self-echo suppression, `waiting` queue cleanup on skill completion, and fixing `_intentions_on` so time-based intentions never misfire on unrelated events with `verb=None`); unified `chat.quiet` learning review on ACP backends via silent, non-looping reflection wakes on existing chat sessions without spawning hidden batch processes.
<!-- zh -->
向 API 与 ACP 后端的 Agent 统一开放 `life__learn_skill` 与 `life__run_skill` 工具，支持 Agent 自主编写带自测的技能、反复执行积累熟练度并由行为树自动编译实现零模型调用接管（并修复了技能 `event.data` 参数绑定、写盘防自回声、技能处理后清理 `waiting` 队列，以及 `_intentions_on` 将定时意图误匹配到 `verb=None` 无关事件的缺陷）；同时打通 ACP 后端的 `chat.quiet` 静默复盘（直接复用现有会话静默反思、零可见消息打扰、不额外起隐藏批处理子进程）。
