---
core: patch
---
Scale default `max_output_tokens` by `reasoning_effort` (`16384` default/none/minimal/low, `32768` medium, `65536` high/xhigh/max) so reasoning models and thinking budgets are not prematurely truncated at 8192 while preserving any explicit positive `max_output_tokens` verbatim, and use native tool-calling wording for `finish_reason="length"` truncation notices when native tools are active.
<!-- zh -->
按 `reasoning_effort` 动态缩放默认 `max_output_tokens`（默认/none/minimal/low 为 `16384`、medium 为 `32768`、high/xhigh/max 为 `65536`），避免高推理档位模型及 thinking budget 在 8192 处被截断或钳制，同时严格保留显式配置的正数 `max_output_tokens`；并在原生工具调用模式下为 `finish_reason="length"` 截断提示使用准确的原生工具续推措辞。
