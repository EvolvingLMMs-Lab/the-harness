---
core: patch
external-agents: patch
agent: patch
---

Recognize Cursor ACP `harness-host` MCP bridge formats (`<server>: <tool>`,
`providerIdentifier`/`toolName`, and duplicate-name permission titles) while
rejecting spoofed external MCP servers, defer/suppress Cursor's anonymous
`MCP: tool` placeholders for host-bridge calls so silent turns latch idle
without triggering a wake storm or duplicate UI steps, accept bare `#handoff-` /
`#act-` action IDs in `inspect_evidence`, and avoid recording undelivered
`room.handoff` wakes as completed prose.
