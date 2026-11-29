---
app: minor
---
Aligned the desktop and web app's text selection and right-click context menu behavior with mature coding-agent workbenches (VS Code, T3 Code, OpenCode): chrome is non-selectable while content areas remain cleanly selectable with themed `::selection`, scoped `Ctrl/Cmd+A`, and streaming selection preservation; a unified `contextmenu.js` layer replaces raw WebView2/browser menus with context-aware menus across inputs, links, images, messages, code blocks, files/diffs, sidebar project headers, and the integrated terminal.
<!-- zh -->
对齐成熟桌面端编码工作台（VS Code、T3 Code、OpenCode）的文本选中与鼠标右键交互：应用外壳默认 `user-select: none`、正文/代码/文件/Diff/输入框精确放开 `user-select: text` 并补齐主题化 `::selection`、作用域 `Ctrl/Cmd+A` 与流式输出选区保护；新增统一 `contextmenu.js` 接管全站右键（屏蔽 WebView2 网页原生菜单，Dev/浏览器模式保留 `Shift+右键`），覆盖输入框编辑菜单、链接预览/外部打开、图片、消息/代码块、文件树/代码查看器/Diff、左侧项目头以及底部终端右键菜单。
