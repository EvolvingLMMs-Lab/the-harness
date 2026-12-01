---
core: patch
agent: patch
app: patch
external-agents: patch
---
Mid-turn commentary emitted before tool calls now settles chronologically above the tool activity group and clears the live reply buffer, so post-tool thinking and waiting keep the live status spinner visible instead of appearing stuck on a blinking cursor.
<!-- zh -->
工具调用前的中间过渡话现在会按时间线定型在工具活动组上方并清空流式回复缓冲，工具结束后进入下一轮思考或等待时能正常显示思考/工作中的活跃状态，不再卡在旧句子的闪烁光标上。
