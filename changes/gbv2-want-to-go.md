---
agent: minor
---
Each agent keeps, per thing, when it last looked, how often it went, how often a thought was needed there and how its thoughts there came out, and computes from them and the world's readings how much it wants to go to each thing. It goes to the thing it wants most when that want is above the real quota's shadow price; otherwise it looks again on the next record, when the quota itself changes, or at the moment the price comes down to that want. Every evaluation is appended to `drive-evaluations.jsonl`, with the reason when no such moment exists. The agent does not use this yet.
