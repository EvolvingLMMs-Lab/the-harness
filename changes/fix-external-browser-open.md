---
app: patch
---
Handle new-window requests from the desktop shell's main window by opening validated `http://` and `https://` URLs in the system default browser, fixing "Open in external browser" actions and `target="_blank"` links.
<!-- zh -->
在桌面壳主窗口注册 `on_new_window` 处理回调，校验后通过系统默认浏览器打开 `http://` 与 `https://` 链接，修复「在外部浏览器打开」按钮、右键菜单及页面内 `target="_blank"` 链接点击无效的问题。
