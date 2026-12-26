---
core: patch
---

### Fix `WorkerSpace._observe()` error handling and cooperative cancellation in `SpaceEnvironment` (#863)

- Catch and translate exceptions in `WorkerSpace._observe()` (`src/harness/space/translate.py`) via `_judge_error()` and normalize non-`Refused` failures to `Refused` (preserving the judged error code and text) so `Space._m_observe()` replies immediately instead of leaving callers hanging until timeout.
- Make `SpaceEnvironment` waits (`_observe`, `act`, `attempt`, `_finish`, `vocabulary`, and vocabulary helper calls) cooperative with `Entry.cancel()` and injected async exceptions via bounded wait slices, and cap default read-only `state`/`observe` timeouts at 60s instead of the full 600s cell deadline.
