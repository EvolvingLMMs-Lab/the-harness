---
name: affinity_reservoir
description: Group waiting events into affinity clusters with self-exciting patience budgets and drain one causally ordered batch when mature.
---

Read-only `program.py` skill implementing a per-cluster affinity reservoir for event batching.

## Inputs

Receives `(event, waiting, now, chat_busy, **args)` from the runtime skill protocol. Works directly on raw `github.notification`, `folder.changed`, `commons.message`, or any event dict carrying optional `data.facets`.

## Outputs

- While waiting or when `chat_busy` is true: `{"holding": true, "recheck_in": <seconds>}` (defers without popping `waiting` or failing the node).
- When a cluster matures in default `mode="escalate"`: `{"escalate": "<summary>", "consume_seqs": [...], "recheck_in": <remaining_or_null>}` (wakes via `T_0`'s `skill_escalated` leaf).
- When a cluster matures in `mode="gate"`: `{"ready": true, "summary": "<summary>", "consume_seqs": [...], "recheck_in": <remaining_or_null>}` (scopes `waiting` / `consume_seqs` for the remaining steps in a `Sequence`).
