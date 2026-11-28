---
app: patch
---
Artifact cards (`write_artifact`) now render at the bottom of the assistant turn beneath the reply instead of above it, keeping surrounding activity groups intact, deduplicating repeated writes to the same filename within a turn, and preventing layout jumps or replayed entry animations during streaming.
<!-- zh -->
方案卡片（`write_artifact`）现在会统一落位在助手本轮回复正文下方而非上方，不再拆散同回合的动作组，同回合重复写入同名文件时保留最新版本，并在流式输出到正文落盘期间保持零位置跳动且不重播入场动画。
