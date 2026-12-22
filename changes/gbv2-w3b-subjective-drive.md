---
agent: minor
---
Add the Ghost Bot v2 subjective drive and wake homeostat (`harness_agent.tree.subjective_drive`). Each agent reads the shared five-channel broadcast field through its own personality weights, a per-source slow reliability weight, open-loop tension and per-node satiation, and wakes the model only when the strongest drive reaches a threshold that rises with its recent wake rate. Every evaluation is appended to `wakes.jsonl`, and the next autonomous wake time is solved from the state instead of polled.
