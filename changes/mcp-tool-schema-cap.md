---
agent: patch
external-agents: patch
---
Enforced a per-tool MCP descriptor byte ceiling (`DEFAULT_MAX_TOOL_SCHEMA_BYTES = 1800`) in `HostToolServer` with progressive description trimming that preserves all JSON Schema parameter names, types, enums, items, and required fields, preventing ACP clients from silently dropping tools exceeding 2 KB. Also tightened verbose `life__chat`, `life__tree_evolve`, and `life__commons` metadata so every resident `life__*` and `browser__*` tool naturally fits under 1,800 bytes.

<!-- zh -->
在 `HostToolServer` 中新增单工具 MCP schema 字节上限（`DEFAULT_MAX_TOOL_SCHEMA_BYTES = 1800`，支持通过 `max_tool_schema_bytes` 配置），超限时按层级渐进裁剪工具及参数描述并完整保留参数名、`type`、`enum`、`items`、`required` 与 `additionalProperties`，避免 ACP 客户端静默丢弃超过 2 KB 的主机工具；同时精简 `life__chat`、`life__tree_evolve`、`life__commons` 的冗长描述，使全部 `life__*` 与 `browser__*` 工具自然控制在 1,800 字节以内。
