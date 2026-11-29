---
agent: patch
---
### OS-Native Folder Watching, Smart Ignore Rules & Non-Blocking Startup

- **Zero-polling Windows directory watcher (`_WinDirWatcher` via overlapped `ReadDirectoryChangesW`)**: Replaced the continuous 3-second full recursive `os.walk` + `Path.stat()` loop in `FolderPlace` with kernel-event-driven directory notifications on Windows (0% idle CPU, instant wakeup on change, immediate shutdown on `close()`).
- **Consistent ignore rules & fast `os.scandir` fallback**: Expanded `IGNORED` to skip worktrees (`.worktrees`, `.wt-*`), tool caches (`.claude`, `.mypy_cache`, `.ruff_cache`, `.cache`), build directories (`target`, `dist`, `build`, `.next`, `.nuxt`, `out`, `coverage`), and simple top-level `.gitignore` directories; replaced `os.walk` + `Path.stat()` with `os.scandir` and adaptive polling backoff (`max(LOOK_SECONDS, scan_seconds * 4)`) on fallback platforms.
- **Non-blocking startup**: `FolderPlace.start()` no longer blocks host/life boot synchronously walking bound project folders.

### 改用系统原生目录监听与智能忽略规则（消除后台高 CPU 占用）

- **Windows 原生内核事件监听（`_WinDirWatcher` / `ReadDirectoryChangesW`）**：在 `FolderPlace` 中以异步内核事件监听替代每 3 秒全盘递归 `os.walk` + `stat()` 轮询，空闲 CPU 占用降至 0%，改动实时触发，`close()` 毫秒级退出。
- **统一忽略规则与快速 `os.scandir` 兜底**：扩展忽略列表以跳过 worktree（`.worktrees`、`.wt-*`）、工具缓存（`.claude`、`.ruff_cache`、`.mypy_cache`、`.cache`）、构建产物目录（`target`、`dist`、`build`、`.next` 等）及 `.gitignore` 顶层目录；非 Windows 平台兜底改用 `os.scandir` 与自适应退避间隔（`max(LOOK_SECONDS, scan_seconds * 4)`），避免大仓库长期吃满 CPU。
- **非阻塞启动**：`FolderPlace.start()` 不再在启动阶段同步阻塞扫描项目目录。
