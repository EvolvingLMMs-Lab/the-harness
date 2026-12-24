---
agent: minor
---
Add the Ghost Bot v2 subjective drive and wake homeostat (`harness_agent.tree.subjective_drive`). Each agent reads the shared five-channel broadcast field through its own personality weights, a per-source slow reliability weight, open-loop tension and per-node satiation, and wakes the model only when the strongest drive reaches a threshold that rises with its recent wake rate. Every evaluation is appended to `wakes.jsonl`, and the next autonomous wake time is solved from the state instead of polled.

Under a day of high broadcast with no outcome reports (three sources, one evaluation a minute, cap 7.2 wakes an hour), the busiest hour is the first, with 37 wakes; from hour 2 on the rate holds at 0.97 times the cap.

A source the agent has learned to filter never takes a wake from a real one and is not rescheduled while it stays loud. A reopened agent decides exactly as it would have kept running, a failed state write after a logged evaluation is replayed from `wakes.jsonl` on the next open, and two writers of one state directory never reuse a `wake_id`. When open loops pile up on one source, the wake rate still settles at the cap (hours 12 to 24 at 1.01 times the cap with 16 loops).
