---
core: minor
agent: patch
---
`search()` now works out of the box in app conversations (defaulting to Exa's public MCP endpoint or configured `TAVILY_API_KEY` / `BRAVE_API_KEY` / `EXA_API_KEY`, configurable via `search.provider`), and disabled or unavailable capabilities (`search`, `environments`, `agents`, and inactive `life.*` tools) are omitted from the model prompt and kernel namespace.
<!-- zh -->
App 对话中的 `search()` 现已开箱即用（默认使用 Exa 公开 MCP 端点或已配置的 `TAVILY_API_KEY` / `BRAVE_API_KEY` / `EXA_API_KEY`，可在 `search.provider` 设置中切换或关闭），并实现能力门控：未开启或不可用的工具（`search`、`environments`、`agents` 及当前对话无权限/未激活的 `life.*` 工具）不再暴露给模型或提示词。
