---
agent: patch
---
Guard `self.current` and `self.sessions` lookups in `Life._is_maintenance_chat()` so partially initialized `Life` instances do not raise `AttributeError` when checking maintenance guards.
<!-- zh -->
在 `Life._is_maintenance_chat()` 中保护 `self.current` 与 `self.sessions` 的访问，避免局部初始化的 `Life` 实例在执行维护通道检查时抛出 `AttributeError`。
