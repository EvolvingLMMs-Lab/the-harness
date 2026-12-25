---
core: minor
agent: minor
external-agents: minor
app: minor
---
An identity's model has one 24-hour limit in dollars, none by default, for everything it does, agents under a plan of your own included. It comes back steadily instead of at midnight; when nothing is left the model is not asked, and what is being answered is stopped. Change it with `the-harness usage --limit DOLLARS|none`, `/usage limit`, or in Budget & Autonomy; `--fill` makes all of it available again. A daily limit you set becomes the 24-hour limit. The settings `agent.daily_budget`, `agent.daily_calls` and `agent.reserve`, the options `--budget`, `--calls` and `--raise-today`, and `Agent.raise_today()` and `set_budget()` are gone; `Agent.quota()` replaces them.
