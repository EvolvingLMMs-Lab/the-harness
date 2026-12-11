---
core: patch
---
Align TUI `general.thinking` display with the settings contract and Desktop GUI: render a single-line `· Thought` header in `collapsed` mode for plain replies and classic reasoning items, stream in-flight reasoning above `_working()` in `expanded` mode before reply text starts, and render settled `task_step(kind="thought")` rows as capped multi-line dim italic (#614).
