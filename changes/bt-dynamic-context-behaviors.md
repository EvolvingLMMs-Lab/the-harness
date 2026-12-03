---
agent: minor
app: minor
---

Enable growing non-code learned behaviors and multi-dimensional Behavior Tree dynamic context mounting:

- Make `code` and `test` optional in `learn_skill` so agents can learn general non-code cognitive/workflow behaviors (e.g. `write_blog`, `review_pr`) as first-class actions alongside executable program skills, with real usage tracking.
- Run 0-LLM Behavior Tree reflection (`assemble_context` + action-scoped `stop` guardrails) whenever a learned behavior/skill is invoked via `run_skill` or `read_skill`, with per-turn incremental node deduplication (`_turn_injected_nodes`), real `uses` telemetry on `inject` leaves, and objective `weekday`/`is_weekend` Blackboard facts.
- Add `scope="scoped"` cold memory (0 tokens in hot turn slices; loaded on demand by Behavior Tree `inject.memory` with L4 shared-space isolation, fixing a bug where `inject.memory` looked up non-existent top-level buckets on `Identity.memory()`), and expose `Scoped` (`按需挂载`) in the desktop app memory UI and `@memory:` picker.
- Update tool schemas, `REVIEW`/`quiet_learning_review` prompts, `tree_evolve` error feedback, and `dreaming` (`extract_context`) so hot memory stays declarative facts while situational rules mount dynamically on composable Behavior Tree branches (`Parallel`/`Selector`/`Sequence`).
