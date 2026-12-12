# Affinity Reservoir Skill

Install into an identity and run its self-test to promote `program.proposed.py` to `program.py`:

```bash
the-harness skills add examples/affinity-reservoir
the-harness agent adopt --test
```

Pure-stdlib, read-only Behavior Tree `program.py` skill that folds pending `waiting` events on a chat into dynamic affinity clusters. Each cluster starts with patience budget `initial_s`, extends by `bonus_s / sqrt(n) * sim` when correlated events arrive (capped by `max_s`, `max_age_s`, and `max_load`), and drains only the matured cluster in causal (`refs`) + max-affinity order via `consume_seqs`.

## Parameters

Pass any subset in the Behavior Tree leaf's `do.args`:

- `initial_s` (float, default `600.0`): initial patience budget when opening a cluster.
- `bonus_s` (float, default `450.0`): base budget extension scaled by `sim / sqrt(extensions)`.
- `max_s` (float, default `1800.0`): cap on a cluster's remaining patience budget.
- `max_age_s` (float, default `3600.0`): hard anti-starvation age cap from first arrival.
- `max_load` (float, default `4.0`): per-cluster cognitive load cap that fires immediately when reached.
- `min_affinity` (float, default `0.25`): minimum pairwise/cluster similarity in `(0, 1]` to join an open cluster.
- `mode` (`"escalate"` | `"gate"`, default `"escalate"`):
  - `"escalate"` returns `{"escalate": summary, "consume_seqs": [...], "recheck_in": ...}` so a single BT leaf routes through `T_0`'s `skill_escalated` node to wake the model.
  - `"gate"` returns `{"ready": true, "summary": summary, "consume_seqs": [...], "recheck_in": ...}` for `Sequence([affinity_reservoir, downstream_action])` composition.
- `match` (dict, optional): explicit event filter (defaults to matching the triggering event's `kind` and `data.kind`).
- `weights` (dict, optional): overrides for `scopes`, `refs`, `terms`, `actor`, `coarse_scopes`.

## Behavior Tree recipe

Place a `Selector` under `dispatch` before `named` (e.g. `order: 450`):

1. `urgent_github_mention`: `when: {event: "github.notification", match: {reason: "mention"}}` -> `do: {wake: {whose: "own"}}`
2. `ignore_draft_pr`: `when: {event: "github.notification", match: {kind: "PullRequest", draft: true}}` -> `do: {nothing: true}`
3. `batch_github_prs`: `when: {event: "github.notification", match: {kind: "PullRequest"}}` -> `do: {skill: "affinity_reservoir", args: {initial_s: 600, bonus_s: 450, max_s: 1800, max_load: 4.0}}`

Connect GitHub with `--repos owner/repo` so `github.notification` carries `author`, `draft`, `labels`, and `body` directly for `ignore_draft_pr` and causal/body affinity clustering.

For zero-LLM `Sequence` composition, pass `mode: "gate"` on Step 1 (`affinity_reservoir`) and attach any downstream `program.py` skill or `wake`/`remind`/`nothing` leaf as Step 2; a downstream `program.py` skill that declares `waiting` receives the matured cluster events in order directly in `waiting`.
