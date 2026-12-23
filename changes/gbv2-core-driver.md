---
agent: minor
---
A Ghost Bot on the v2 core now runs. On every new record, at the moment the day's quota allows what it wants most, or when the quota itself changes, it settles its earlier uses of the model, compares how much it wants to go to the App, its browser, its terminal and its notebook, and goes or does nothing. Where it goes it looks, performs a stored way of exactly that situation, or uses the model once and performs what the answer asks for. Every step is logged under `core/agents/<id>/driver/`. With its daily limit of calls used up, or without one (`agent.daily_calls = 0`), it does nothing. `tools/ghost_v2_check.py` checks the five hard rules on a service's logs, and `tools/ghost_v2_story.py` tells in Chinese what each agent did.
