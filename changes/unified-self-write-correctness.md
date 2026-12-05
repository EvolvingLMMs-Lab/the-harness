---
agent: minor
---
Adds server-side `idempotency_key` deduplication and optimistic `expected_seq` staleness checks for Commons room sends, monotonic `version` CAS (`stale`), atomic Outbox step claims (`Claim(task_id:step_seq)`) with `outcome_unverified` crash recovery for non-idempotent actions, and fail-closed `TaskAuth.auth_rev` CAS revocation linked to private task revocations and scoped place norm tightening.
<!-- zh -->
为 Commons 房间消息新增服务端 `idempotency_key` 幂等去重与乐观 `expected_seq` 过时检查，为实时任务板新增单调 `version` 乐观锁（`stale`）、原子 Outbox 步骤认领（`Claim(task_id:step_seq)`）及非幂等动作崩溃后的 `outcome_unverified` 强制核验机制，并引入联动私域任务撤销与按场所收紧规范的 `TaskAuth.auth_rev` CAS 撤权门禁。
