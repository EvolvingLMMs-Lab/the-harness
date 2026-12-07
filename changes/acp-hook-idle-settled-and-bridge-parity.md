---
core: patch
agent: patch
external-agents: patch
---
Exclude Harness-managed ephemeral ACP pre-tool hook configs from workspace and folder mutation snapshots, make isolated `AGENTS.md` sync byte-idempotent so silent `active_idle` wakes latch settled cleanly, and accept Antigravity `default_api:` prefixes in `approval.is_host_bridge_tool`.
<!-- zh -->
将 Harness 管理的临时 ACP 预工具钩子配置文件从工作区与目录变更快照中排除，使隔离目录 `AGENTS.md` 同步具备按字节幂等性，避免静默 `active_idle` 唤醒被误判为工作区改动并反复循环；同时在 `approval.is_host_bridge_tool` 中兼容 Antigravity `default_api:` 前缀。
