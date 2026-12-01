---
app: patch
---

Fix embedded native browser occlusion in the desktop app: only hide the child WebView when a floating menu/popover/drawer actually intersects the browser stage (so opening left-sidebar menus such as the Ghost Bot switcher no longer blanks the browser), include the `Ctrl+K` command palette (`.pal-layer`) in modal occlusion, flip tooltips above anchors when placing them below would be covered by the native browser, share one overlay catalog with approval focus guards, and reuse the browser stage `ResizeObserver`.

<!-- zh -->

修复桌面端内置原生浏览器的遮挡判定：仅当悬浮菜单、气泡或抽屉与右侧浏览器区域实际重叠时才隐藏子 WebView（打开左下角 Ghost Bot 菜单等左侧菜单时不再导致右侧网页空白）；将 `Ctrl+K` 命令面板（`.pal-layer`）纳入模态遮挡清单；当按钮下方会被原生浏览器遮挡时自动将 Tooltip 翻转到上方显示；与审批焦点保护共用同一份浮层清单，并复用浏览器容器的 `ResizeObserver`。
