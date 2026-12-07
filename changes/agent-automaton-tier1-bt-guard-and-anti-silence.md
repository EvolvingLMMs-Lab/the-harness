---
agent: minor
core: minor
---

Unify Tier 1 action-through-tree guardrails (`_assemble_action_reflex`) across `Life.act()` (including `commons.*`), all `life__*` host tools on both direct-API and ACP MCP surfaces, and direct-API native `python` execution (`TaskRun.action_guard`), with host-verified `action.refused` internal events; surface missing/archived memory pointers, skill injection errors/truncations, and turn-context block errors visibly (with L4 shared-room redaction) instead of silently swallowing them; and prevent `policy_compiler.distill()` from resurrecting explicitly removed Behavior Tree nodes.
