---
agent: patch
---

Surface the matched Behavior Tree wake branch name and `about` guidance (`[Matched branch: <node> — <about>]`) on private autonomous wakes so fresh default-seeded agents without `tree_outline` in `base_context` receive distinct branch context (for example `skill_unachieved_model_step` vs `skill_unachieved`), while preserving L4 shared-room isolation.
