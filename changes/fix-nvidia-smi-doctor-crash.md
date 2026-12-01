---
local-models: patch
---
Handle non-zero `nvidia-smi` exits and malformed or `[N/A]` GPU rows gracefully in `the-harness doctor` instead of crashing with a `ValueError`.
<!-- zh -->
修复 `nvidia-smi` 返回非零退出码或输出异常 / `[N/A]` 行时 `the-harness doctor` 因 `ValueError` 崩溃的问题。
