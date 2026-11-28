---
core: patch
agent: patch
app: patch
---
User messages in idle chats now appear immediately in the thread above working/thinking indicators without a fade-in delay, and `Session.turn` emits the `user` event before taking git checkpoints while preserving full rewind and file-restore compatibility.
<!-- zh -->
空闲对话中发送的用户消息现在会立即显示在“工作中 / 思考中”提示上方且无渐显延迟；同时 `Session.turn` 会在生成 git 检查点前先发出 `user` 事件，并完整保留回退与文件恢复能力。
