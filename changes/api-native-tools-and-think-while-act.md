---
core: minor
agent: minor
---
API conversations now use native OpenAI/OpenRouter tool calling (`tools=[...]`) by default (configurable via `tool_calling = "auto" | "native" | "text"`), executing host `life__*` tools directly without starting a Python kernel, preserving non-blocking Think-While-Act execution for `python`/`wait`/`answer_program`, unifying API and ACP wake/tool prompts, and hardening DSML fallback parsing against zero-width characters and ASCII pipes.
<!-- zh -->
API 对话现默认使用原生 OpenAI/OpenRouter `tools=[...]` 工具调用（支持通过 `tool_calling = "auto" | "native" | "text"` 配置）：宿主 `life__*` 工具零冷启动直连执行，完整保留 `python`/`wait`/`answer_program` 非阻塞“边做边想”并发语义，统一 API 与 ACP 的唤醒/工具提示词单一事实源，并加固零宽字符与半角竖线 DSML 兜底拦截。
