---
bump: minor
---

Add the Phase 2 Continuous Thought Engine for autonomous agents:
- Introduce `sender="internal"` on `TaskRun.send_message()` with opt-in assistant prefill (`supports_prefill`), stripping `"Message from the user:"` and mechanical trigger boilerplate on autonomous thought continuations and opening every moment with an explicit first-person (`我/我要` or `I/I want to`) Prefill-Thought stem.
- Replace fixed-duration cognitive timers with pure causal `turn.settled` -> `thought_momentum` (soft evolvable node on `agent/ghost-bot` under `paced_own`), yielding immediately on incoming work and terminating cleanly on cognitive saturation without runaway loops.
- Extend `intend()` with `kind="thread"`, `note`, and `touched_at` for unified persistent open loops rendered as `"Still on my mind:"` (zero arbitrary day-expiry).
- Add isomorphic cross-space `Chats.recent_snapshot()` and `spaces_overview` context provider with strict L4 privacy isolation in shared chats, and remove routine prompt bloat (`tree_outline` / `OWNER_REACTION` / domain-prior `"before coding"` and `"researching"`).
