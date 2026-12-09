---
app: patch
---
Prevent accidental WebView Back navigation (such as macOS trackpad back-swipe gestures or browser Back shortcuts) from returning the desktop app to the local start splash screen (`index.html`) after the host page has loaded, fix start-page URL detection for the non-special `tauri://` scheme in `show_start`, and make the start page automatically reopen the running host page if ever revisited while the host is already ready.
<!-- zh -->
修复桌面端在应用加载完成后因触发 WebView 后退导航（如 macOS 触控板双指右滑或浏览器后退快捷键）误退回启动页 `index.html` 并永久卡在“正在启动 The Harness…”的问题：拦截已加载主页面后的异常回退导航、修复 `show_start` 对 `tauri://` 协议 URL 的判定，并在启动页检测到后台服务已就绪时自动跳回主界面。
