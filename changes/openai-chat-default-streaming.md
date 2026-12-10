---
core: minor
---
OpenAI-compatible providers (`openai_chat`, including `custom` and `ollama`) now stream replies over SSE by default with `stream_options.include_usage` for token accounting (falling back automatically on gateways that reject `stream_options`). Streaming can be toggled globally via `model.stream` in `config.toml` or per model entry in `models.json` (applies to both `openai_chat` and `openrouter`).
<!-- zh -->
OpenAI 兼容提供商（`openai_chat`，含 `custom`、`ollama` 等）现在默认开启 SSE 流式输出并附带 `stream_options.include_usage` 统计 token 用量（遇到拒绝该字段的严格网关时自动降级兼容）。可通过 `config.toml` 的 `model.stream` 或 `models.json` 单条模型的 `stream` 字段按需开关（同时作用于 `openai_chat` 与 `openrouter`）。
