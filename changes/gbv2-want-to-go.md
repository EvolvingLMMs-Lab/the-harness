---
agent: minor
---
Each agent keeps, per thing, when it last looked, how often it went, how often a thought was needed there and how its thoughts there came out, and computes from them and the world's readings how much it wants to go to each thing. It goes to the thing it wants most when, spending at its pace so far on opportunities at least that good, the quota of uses of the model for the current period lasts to the period's end; it keeps its own record of those uses and never goes once the limit is used up. Otherwise it looks again on the next record, when the quota changes, or at the moment that pace allows it. An evaluation needs the current period and its limit; every evaluation is appended to `drive-evaluations.jsonl`, with the reason when there is no such moment.
