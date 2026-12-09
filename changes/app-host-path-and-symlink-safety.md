---
app: patch
---
Block Windows drive-relative chat ID escapes in `_artifacts_dir_from_row()`, `..` parent traversal in `/api/app/skill`, raw UNC paths in `/api/app/open_path`, and symlink crashes/leaks in `place`, `place_search`, and `place_changes`.
<!-- zh -->
修复 `_artifacts_dir_from_row()` 的 Windows 盘符相对路径逃逸、`/api/app/skill` 的 `..` 父目录越界、`/api/app/open_path` 的原始 UNC 路径绕过，以及 `place`/`place_search`/`place_changes` 中的符号链接越界与崩溃问题。
