---
agent: minor
---

Enable organic nested Behavior Tree subtree growth and topology consolidation:

- Fix agent-authored node ownership: nodes created by the agent via `life.tree_evolve` during owner chats are tagged `origin.by='agent'` (instead of `'owner'`), allowing background `own`-authority `quiet_review` and `dreaming` to `wrap`, `edit`, `move`, and refactor them while explicit `owner_reaction` rules remain `origin.by='owner'` protected.
- Add `Tree.describe_custom_context()` and include compact custom Behavior Tree context branches in private `Learning.notes()` and `tree_evolve` responses (strictly L4-isolated from shared spaces, 0 lines when empty) so the agent never edits its context tree blind.
- Add atomic multi-op `tree_evolve(op="batch", ops=[...])` (with rollback on validation failure and optional `target_when` on `wrap`) so flat leaves can be refactored into nested `Parallel`/`Selector` subtrees in a single Git commit, and add `supersedes` to `learn_skill` to cleanly retire narrower behaviors when generalizing.
- Add `Learning.consolidate_topology()` inside `dream()` (and matching ACP `submit_quiet_dream` parity) to unify overlapping narrow behaviors, factor mixed `scoped` memories into universal vs per-place/time layers, and refactor flat sibling leaves into nested `Parallel[collect]` + `Selector` subtrees.
- Give `Learning.review()`, `Learning.dream()`'s daily review, and ACP `quiet_learning_review` full visibility into existing hot `memory`, cold `scoped_memories`, and `custom_tree` (strictly L4-isolated on shared chats), forbid reconstructing lossy duplicates from truncated logs, and run daily review strictly before `consolidate_memory()` and `consolidate_topology()` so topology consolidation is always the final authoritative pass.
