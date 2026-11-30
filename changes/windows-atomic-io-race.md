---
core: patch
agent: patch
---
Fix intermittent Windows `PermissionError` failures when concurrent turns or background tasks read and replace model or state files.
<!-- zh -->
修复 Windows 下并发对话或后台任务同时读写模型配置与状态文件时偶发的 `PermissionError` 报错。
