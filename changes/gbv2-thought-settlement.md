---
agent: minor
---
Whether a use of the model was worth it is settled afterwards, from the records alone (`harness_agent.memory.thought_settlement`): each use is recorded as a `Thought`, `settle` gives its state (pending, 爽 or 不爽) from the thoughts, the event record and the time, and `SettlementLog` keeps every change of state. A use that wrote something is given up only once it has waited longer than anything written in the same place ever waited for its follow-up. Not connected to the running agent yet.
