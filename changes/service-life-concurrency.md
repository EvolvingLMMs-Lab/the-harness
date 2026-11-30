---
agent: patch
---

Serialize per-identity `Life` startup and teardown in `Service` (`packages/agent/harness_agent/life.py` and `host.py`) so concurrent host requests for a newly created or switched identity cannot spawn duplicate `Life` instances, leak orphan threads, or collide on `.turn.lock` with `BlockingIOError`.

<!-- zh -->

为 `Service` 的身份生命周期管理（`packages/agent/harness_agent/life.py` 与 `host.py`）补齐按身份粒度的并发锁与快照遍历，避免新建或切换身份时的并发请求重复启动多个 `Life` 实例、泄露孤儿线程并争抢 `.turn.lock` 报 `BlockingIOError`。
