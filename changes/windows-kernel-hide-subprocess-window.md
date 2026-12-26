---
core: patch
---

Default `subprocess.Popen` inside Windows Python kernel workers to `CREATE_NO_WINDOW` when no explicit console flag is set, preventing model-written scripts from flashing visible `cmd`/`conhost` windows.
