---
core: minor
agent: minor
---

Implement Layer 6 pluggable App task policies, target-link synchronization, and verified zero-task Agent independence (spec 6.2, 2.2, 2.3):
- Strengthen `TasksBoardService` (`src/harness/app_services/tasks_board.py`) and `PlatformDB` (`db.py`) with `assignee_only` visibility and EventBus audience isolation, atomic anti-hijack CAS claiming, prerequisite lock validation, protocol-neutral `target_ref` checks, and an isolated `app_task_policy_state` table.
- Add a read-only, exception-isolated in-process observer hook (`subscribe`/`unsubscribe`) with reentrancy protection to `EventBus` (`events.py`), leaving the other seven App capability services untouched and free of task-system imports.
- Introduce replaceable App-side `TaskPolicy` protocol, pure JSON declarative condition evaluator (`spec_eval.py`), built-in `NullTaskPolicy`, `BountyOnlyTaskPolicy`, `DeclarativePackTaskPolicy`, and bundled `default_onboarding_v1.json` pack under `src/harness/app_services/task_policies/`, wired with runtime hot-swapping on `AppPlatform` and minimal `HostServer` participant-ready notification.
- Complete `AppClient.tasks_update`/`tasks_delete` and upgrade `/App/任务` world boundary mapping (`packages/agent/harness_agent/world/app_objects.py`) with two-level safe target-link resolution (`exact`/`fallback`/`unresolved`), multi-role links, `tasks_read(prune=True)`, and lazy re-binding while strictly locking `/App/任务`'s top-level program set.
- Add end-to-end contract tests in `tests/test_world_layer6.py` (registered in `tools/dev_check.py`) verifying policy hot-swap, multi-participant isolation, prerequisites + CAS, event-driven progressive disclosure & out-of-order completion, anti-nagging dismissal, lazy target-link re-bind, full zero-task independence with a real B4/B5 Agent, and AST zero-reverse-import / neutrality audits.
