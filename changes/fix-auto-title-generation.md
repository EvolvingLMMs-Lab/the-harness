---
agent: patch
---

### English
- Fix conversation auto-title generation across reasoning models and ACP backends: disable thinking where supported, raise the one-shot output budget with an automatic reasoning retry when empty or rejected, skip unconfigured HTTP fallback entries lacking credentials, and enable clean inline `<chat_title>` extraction for native ACP new chats.

### 中文
- 修复推理模型与 ACP 后端的对话自动标题生成：在支持的提供商上关闭思考并提高单次取名输出预算（返回空正文或拒绝关闭思考时自动重试一次），跳过未配置密钥的 HTTP 回退模型，并为原生 ACP 新对话补齐无闪烁的内联标题提取。
