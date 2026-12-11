---
core: patch
agent: patch
---
Fix an `UnboundLocalError` in `Service.start()` when an identity fails to boot and deterministic self-healing finds nothing to repair, restoring per-identity fault isolation and surfacing the real startup error instead of aborting the entire agent background service.
<!-- zh -->
修复 `Service.start()` 在某个身份启动异常且自动修复无匹配项时因缺少 `as error` 触发 `UnboundLocalError` 导致整个 agent 后台服务跳过启动的问题，恢复单身份故障隔离并透出真实错误原因。
