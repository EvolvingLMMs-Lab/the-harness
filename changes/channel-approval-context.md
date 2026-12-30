---
agent: patch
---

Include structured 0-LLM context (identity, chat title and authority, latest turn commentary/user context, place/working directory, policy reason, and secret-scrubbed command/target) in approval prompts sent to external IM channels, automatically using markdown cards (`*.send_card`, e.g. Feishu Card JSON 2.0) when supported with safe plain-text fallback.
<!-- zh -->
为发送到外部即时通讯频道的审批提示补齐确定性 0-LLM 上下文（身份名、所属会话标题与权限来源、触发前最近一条对话/说明、场所与工作目录、拦截策略原因以及经密钥脱敏后的命令或目标），并在通道支持 Markdown 卡片（如飞书 `feishu.send_card` Card JSON 2.0）时自动以卡片发送，不支持或发送失败时安全回退至纯文本。
