---
app: patch
---
Extract a shared `steps.js` formatter consumed by both the chat feed and the trajectory timeline panel (fixing `[object Object]` checkpoints, duplicate `run Run` prefixes, missing extension badges, and blank model-call rows), unify live preparing/thinking/working indicators into a single ring-spinner language, redesign the image preview into an immersive zoomable dark lightbox, and mount floating menus/toasts inside the active modal `<dialog>` Top Layer.
<!-- zh -->
抽离共享模块 `steps.js` 作为对话流与右侧时间线面板的唯一工具步骤格式化来源（彻底修复时间线中的 `[object Object]` 检查点、重复 `run Run` 前缀、缺失的文件类型徽标与空白模型推理行）；统一工作区准备、思考等待与工具执行为同一套左对齐圆环状态语言；重做图片预览为无白框沉浸式可缩放暗色灯箱，并将右键菜单与 Toast 挂载至顶层 `<dialog>` 容器修复图片右键不可用问题。
