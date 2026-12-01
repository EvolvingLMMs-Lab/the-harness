---
agent: minor
---
Exposed `life__learn_skill` and `life__run_skill` directly to both API and ACP agents so an autonomous agent can author self-tested skills, execute them to accumulate proficiency, and organically compile recurring skill executions into zero-LLM Behavior Tree nodes; unified `chat.quiet` learning review on ACP backends via silent, non-looping reflection wakes on existing chat sessions without spawning hidden batch processes.
<!-- zh -->
向 API 与 ACP 后端的 Agent 统一开放 `life__learn_skill` 与 `life__run_skill` 工具，支持 Agent 自主编写带自测的技能、反复执行积累熟练度并由行为树自动编译实现零模型调用接管；同时打通 ACP 后端的 `chat.quiet` 静默复盘（直接复用现有会话静默反思、零可见消息打扰、不额外起隐藏批处理子进程）。
