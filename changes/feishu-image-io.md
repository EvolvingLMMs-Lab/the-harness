---
feishu: minor
agent: minor
---

Add inbound and outbound image support to the Feishu/Lark channel (`image` messages, embedded `post` rich-text images cached locally, and `feishu.upload_image` / `feishu.send_image` / `feishu.reply_image` verbs) and ingest local channel attachments into message content blocks (`LifeChat._as_event`) so both HTTP models and external agents receive them natively.
<!-- zh -->
为飞书 / Lark 频道新增双向图片收发能力（支持接收 `image` 与 `post` 富文本内嵌图片并缓存到本地，以及 `feishu.upload_image` / `feishu.send_image` / `feishu.reply_image` 发图动词），并在 `LifeChat._as_event` 中将外部频道的本地附件统一转存为消息内容块（`ContentBlock`），使 HTTP 模型与外部 Agent 均可原生接收图片。
