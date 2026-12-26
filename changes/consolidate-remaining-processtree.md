---
core: patch
external-agents: patch
workspace: patch
---
### Consolidate remaining managed subprocess call sites onto `ProcessTree` (#829 Phase 2)

- Attach `ProcessTree` with POSIX `start_new_session=True` to `harness.host.login.run()` (`src/harness/host/login.py`) and `SpaceEnvironment.for_worker()` (`src/harness/space/environment.py`) so host-login and translation-layer child process trees are reaped cleanly on shutdown, timeout, or parent crash.
- Replace ad-hoc `taskkill /F /T` and `os.killpg` teardown in `StdioServer` (`src/harness/services/mcp_stdio.py`), ACP `Peer` (`packages/external-agents/harness_external_agents/acp.py`), and workspace `Process` (`packages/workspace/harness_workspace/worker.py`) with shared `ProcessTree` lifecycle management.
