---
agent: patch
---
Reconcile Windows `FolderPlace._watch_windows` (`ReadDirectoryChangesW`) events against a regular-file baseline so NTFS directory `LastWriteTime` updates and ephemeral ACP hook directory churn (`.agents`, `.codex`, `.gemini`, `.cursor`) no longer emit false `folder.changed` wakes, while preserving full POSIX parity for file deletions, subtree removals, directory renames, `.gitignore` updates, and kernel buffer-overflow recovery.
<!-- zh -->
将 Windows `FolderPlace._watch_windows`（`ReadDirectoryChangesW`）事件与常规文件基线对齐，过滤 NTFS 目录 `LastWriteTime` 元数据抖动及临时 ACP 钩子目录（`.agents`、`.codex`、`.gemini`、`.cursor`）生命周期噪音，不再误触发 `folder.changed` 唤醒，同时保持与 POSIX 一致的文件删除、子树删除、目录重命名、`.gitignore` 刷新及内核缓冲区溢出恢复语义。
