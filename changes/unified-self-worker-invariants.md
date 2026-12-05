---
agent: minor
external-agents: patch
---

Enforce four hard L4 invariants for parallel temporary workers (`WorkerRun`) and monotonic capability/taint ceilings across spawned windows, completing Unified Self & State Consistency v4:

- **Zero identity write authority**: Workers expose strictly read-only host tools across API and ACP backends and fail closed on direct calls to memory, Behavior Tree, skill, persona, norm, place policy, intention, calendar, room, showcase, feeds, and task mutation entrypoints.
- **Monotonic taint and capability ceiling inheritance (`Cap(worker) <= Cap(spawning_turn)`)**: Enforces ordered lattices for `mode`, `authority`, `trust`, and monotonic `tainted` propagation across all spawned windows; escalation and taint-laundering attempts fail closed, and workers cannot spawn nested windows.
- **Workspace/resource isolation and `TaskAuth.auth_rev` CAS linkage**: Persists bounded `max_calls`/`max_seconds` envelopes and isolated workspaces in `<identity>/workers.json` (zero SQLite handles), and fails closed if the bound task is revoked or its `auth_rev` advances via place norm tightening.
- **Evidence-not-memory receipts**: Worker completion records only host-minted `verified=False` `worker_receipt` entries linked to private `worker_evidence:<id>` files accessible solely through L4-gated `inspect_evidence` in verified private contexts.

---

为并行临时工（`WorkerRun`）落地四条硬 L4 不变量与单调权限/污点上限继承，补齐统一自我与状态自洽 v4 的最后一块拼图：

- **零身份写权**：在 API 与 ACP 双后端彻底剥离临时工的所有身份写工具，并在宿主 L4 入口对直接绕过调用 fail-closed 拒绝，确保长期记忆、行为树、`SOUL.md`、`USER.md` 及房间状态不被临时工改动。
- **单调污点与权限上限继承（`Cap(worker) <= Cap(spawning_turn)`）**：对 `mode`、`authority`、`trust` 及单调 `tainted` 强制执行格序继承，越权升级或清除污点一律 fail-closed 拒绝，且临时工禁止再派生子窗口。
- **工作区/资源隔离与 `TaskAuth.auth_rev` 联动**：在 `<identity>/workers.json`（零 SQLite 句柄、原子写 + 锁）中持久化隔离工作区与 `max_calls`/`max_seconds` 上限，任务被私域撤权或 place norm 收紧递增 `auth_rev` 时回执提交立即 fail-closed 拦截。
- **证据回执非记忆**：临时工产出仅以宿主签发、未核验（`verified=False`）的 `worker_receipt` 落盘并指向私有 `worker_evidence:<id>` 证据句柄，仅私域可通过 `inspect_evidence` 查证，共享房间零泄露。
