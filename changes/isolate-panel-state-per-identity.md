---
packages:
  app: patch
---
### English

- Isolate side-panel tabs, open image/file/artifact viewers, file trees, git changes caches, terminals, expanded lists, and async panel responses by `(identity, chat)` instead of `chat` alone so switching Ghost Bots on `main` never leaks one bot's open artifact image or panel state into another bot.
- Scope inline artifact hydration keys (`_artImgKey`, `_artVidKey`, `_widgetKey`) by `(identity, chat)` and reset `workspaceStats` on identity switches.

### 中文

- 将右侧面板标签页、已打开的图片/文件/产物预览、文件树、Git 改动缓存、底部终端、展开列表状态及异步面板回调按 `(identity, chat)` 隔离，修复在 `main` 对话下切换不同 Ghost Bot 时前一个 Bot 打开的产物图片或面板状态串入另一个 Bot 的问题。
- 为内联产物卡片的水合键（`_artImgKey`、`_artVidKey`、`_widgetKey`）补充 `(identity, chat)` 作用域，并在切换身份时清理 `workspaceStats`。
