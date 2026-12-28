---
agent: patch
---
A channel account or server connected while the agent is paused or has no model is listed as `waiting`, with the reason, and nothing starts it until the agent goes on, also after the session host restarts; before, a restart started it while `the-harness channels` listed nothing, and it stayed `connecting` once the agent went on. `the-harness channels remove` takes such an account back, and `add`, `remove` and `disconnect` say when what they did waits for the agent to go on.
