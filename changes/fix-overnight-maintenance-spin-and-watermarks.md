---
agent: patch
---

- Fix two overnight autonomous runtime spin/stall bugs:
  - Avoid calling `.complete()` on ACP `AgentChoice` handles in `_invoke_blank_model` (preferring configured `review_model`, never closing borrowed `MAIN` model handles, and catching exceptions safely), always advance `last_blank_episode_id` in `maintain_from_settled_episodes`, and book a deterministic wake verdict (`valuable`/`wasted`) when no blank API model is configured.
  - Clear `Learning.state["unconsolidated_turns"]` via `Learning.mark_turns_consolidated()` after clean `builtin.update_memory` completions so `memory_consolidation` does not re-trigger every 300s.
