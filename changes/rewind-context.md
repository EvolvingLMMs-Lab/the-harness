---
agent: patch
---
After you rewind a chat, the next turn knows the conversation you kept and nothing you took back: the kept messages are carried as the turn's summary (the model's own checkpoint is cleared by the rewind, so before it forgot them too), and a summary from an earlier compaction can no longer bring back what was rewound away.
<!-- zh -->
回退对话之后，下一轮会知道你保留下来的对话，而不会知道被你撤回的内容：保留的消息会作为这一轮的摘要带上（回退会清掉模型自己的检查点，所以以前连保留的消息也一起忘了），之前压缩上下文时生成的摘要也不会再把被回退掉的内容带回来。
