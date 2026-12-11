---
core: patch
---

Auto-recover from unexpected Python `KernelDied` crashes (such as container OOM SIGKILL `-9`, native crashes, or cell timeouts) in both native-tool and XML `<python>` execution paths instead of aborting the entire `TaskRun` session. A crashed kernel is closed, cleared alongside stale running program/unit state, and its active library entries are re-enqueued so a fresh kernel starts automatically on the next `python` call, bounded by `MAX_CONSECUTIVE_KERNEL_CRASHES = 3` while preserving interrupt, wall-time, and SIGTERM episode-shutdown handling.
