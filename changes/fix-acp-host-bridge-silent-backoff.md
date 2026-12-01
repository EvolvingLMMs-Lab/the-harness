---
agent: patch
external-agents: patch
---

Suppress raw ACP `tool_call` telemetry for Harness's loopback `harness-host` MCP bridge tools (such as `end_turn_silent` and `life__*`, already handled via `host_tool`) and ignore host-bridge skill labels in `Life._record_wake_trace`, so silent ACP `world.idle` wakes record `decision="silent_done"` and preserve exponential idle backoff instead of resetting to 300s every turn.
