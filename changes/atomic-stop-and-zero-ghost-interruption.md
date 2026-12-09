---
core: patch
agent: patch
app: patch
---
Stopping a chat atomically clears queued background wakes, prevents interrupted turns from chaining follow-up reviews or re-wakes, hides zero-output background stop notices from foreground chat feeds, and localizes interruption reasons across the desktop app and terminal chat.
<!-- zh -->
停止对话时自动清空排队中的后台唤醒任务，禁止已中断回合继续触发后续复盘或重新唤醒，隐藏零输出后台中断在前台对话中的幽灵提示，并在桌面端与终端对话中本地化中断原因显示。
