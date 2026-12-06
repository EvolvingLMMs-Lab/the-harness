---
agent: patch
---

Memory use stats now say how an entry is loaded (`loaded`: `always_hot` or `on_demand`). The capacity-refusal table lists on-demand entries first (least recently used first, with how long uses have been recorded) and always-in-context entries apart (largest first), so global, project and chat entries no longer read as unused just because loading them every turn is not counted. The quiet consolidation prompt says to judge always-hot entries by size and fit, not by `uses`.
