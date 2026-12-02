---
agent: patch
---

### English
- Fix `[WinError 5] Access is denied` when deleting an identity or re-initializing its Behavior Tree Git repository on Windows by introducing a shared `rmtree_force` helper in `harness_agent.state` that clears read-only attributes on `.git/objects/` files before unlinking.

### 中文
- 修复 Windows 下删除身份或重建行为树 Git 仓库时因 `.git/objects/` 只读文件触发 `[WinError 5] 拒绝访问` 的问题：在 `harness_agent.state` 抽离统一的 `rmtree_force` 工具函数，删除前自动清除只读位再重试，并替换身份删除、树仓库初始化、打包与工作区清理处的裸 `shutil.rmtree` 调用。
