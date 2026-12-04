---
agent: patch
external-agents: patch
---

Isolate per-session `SharedAcpPeer` instances by run directory whenever a session registers `host_tools` or a connector bridge (and close dedicated peers on teardown), eliminating cross-window `harness-host` MCP cross-talk and duplicate `harness-host_<hash>` bridges; tighten `DEFAULT_MAX_TOOL_SCHEMA_BYTES` to 1,450 B; and stop coarse `approval.present()` default `"change"` effects from overriding verified read-only shell probes in ACP permission mediation (`on_acp_permission` -> `scope.resolve_action_targets`).
