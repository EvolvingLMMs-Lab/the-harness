---
computer: patch
---
### Consolidate `packages/computer` subprocesses onto `harness.sdk.ProcessTree` (#829 Phase 2)

- Attach `harness.sdk.ProcessTree` with POSIX `start_new_session=True` to shared `Chrome` and workspace `Worker` subprocesses in `packages/computer/harness_computer/workspaces.py`, ensuring orphan descendants and handles are cleaned up on stop or crash.
- Replace the duplicated inline Win32 `_job_for()` ctypes wrapper and `_kill_tree()` `taskkill`/`killpg` teardown in `packages/computer/harness_computer/desktop/vm.py` with `harness.sdk.ProcessTree`, while preserving Linux `PR_SET_PDEATHSIG` and QEMU QMP graceful shutdown timing.
