---
core: patch
agent: patch
---
The terminal transcript viewer (`Ctrl+O` / `/transcript`) now loads full model call details and reasoning instead of stripped placeholders, and multi-step turns retain non-streamed model reasoning after tool calls.
<!-- zh -->
终端详情视图（`Ctrl+O` / `/transcript`）现在会加载完整的模型调用详情与思考过程（不再显示被裁剪的空占位行），且多步工具调用回合在工具执行后也能保留非流式返回的思考内容。
