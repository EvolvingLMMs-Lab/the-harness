---
agent: patch
---
Two `the-harness agent new ID` for the same id at the same moment no longer both report a new identity: one creates it, and the other is told that the identity exists already.
<!-- zh -->
同时对同一个 id 执行两次 `the-harness agent new ID` 时，不再两次都报告建好了新身份：一次创建成功，另一次得到“该身份已存在”的提示。
