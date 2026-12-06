---
core: minor
agent: minor
external-agents: minor
---
ACP conversations negotiate protocol-native system prompt append (`sessionCapabilities.systemPrompt` and Antigravity `_meta.antigravity.systemPrompt.append`) or unified isolated `AGENTS.md` (with `.gemini/settings.json` for Gemini CLI, never writing into user project folders), while native API conversations deliver per-turn dynamic context chronologically via mid-conversation system messages (folding transparently for providers that restrict system messages to index 0) and remove alienating reference-attachment and disk-filename framing.
<!-- zh -->
ACP 会话优先通过协议原生 `systemPrompt` 追加（标准 `sessionCapabilities.systemPrompt` 与 Antigravity `_meta.antigravity.systemPrompt.append`）或隔离会话目录内统一的 `AGENTS.md`（Gemini CLI 通过 `.gemini/settings.json` 指向同一份 `AGENTS.md`，绝不写入用户项目目录）交付静态身份与行为准则；原生 API 会话将每轮动态上下文按时间顺序以对话中 `system` 消息交付（对仅支持首条 `system` 的模型自动折叠），并移除外部附件式与磁盘文件名提示的异化包装。
