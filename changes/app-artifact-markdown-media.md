---
app: patch
---
Resolve embedded local images and videos inside Markdown artifacts in the side-panel viewer, routing sibling artifact filenames to `/api/app/artifact?raw=1` and workspace paths to `/api/app/place_file?raw=1`.
<!-- zh -->
修复右侧 Artifact 面板中 Markdown 文档内嵌本地图片与视频无法渲染的问题，支持同会话产物图片走 `/api/app/artifact?raw=1`、工作区相对路径走 `/api/app/place_file?raw=1`。
