---
agent: patch
---
Fail closed when `expected_auth_rev` is omitted on tasks tightened to `auth_rev > 1`, automatically pin the baseline `auth_rev` on private-to-room handoffs, and document `last_progress` as a room-projected public field.
<!-- zh -->
任务经收紧升至 `auth_rev > 1` 后省略 `expected_auth_rev` 时强制 fail-closed 拦截，私域发往共享房的交办自动钉住发出时的基线 `auth_rev`，并明示 `last_progress` 属共享房公开投影字段。
