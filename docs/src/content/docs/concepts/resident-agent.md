---
title: "Ghost Bot (resident agent)"
description: "How a Harness Ghost Bot keeps working autonomously across the four-layer loop: a resident service, a Git-backed Growing Behavior Tree judged at zero model cost, pure-trait SOUL.md-governed language model wakes, a PolicyCompiler, an unbounded Blackboard memory with bounded hot registers, CDL goal-checked skills, a safety layer, and four frontends."
---

A **Ghost Bot** ([Keep Ghost Bot identities](/docs/use/identities/)) is not an app you open
and close. Once installed it keeps working across the four-layer architecture (language model,
programs and learned policies, reactive layer, safety layer): it watches the places you
connect, answers what happens there, compiles recurring decisions into zero-cost nodes in its
Growing Behavior Tree, and learns within its budget. The app, the terminal
(`the-harness` / `harness`) and chat channels attach to the same resident life; closing them
changes nothing.

In every user-facing interface, **`ghost` and `agent` are strictly equivalent**:
`the-harness ghost` ≡ `the-harness agent`, `/ghost` ≡ `/agent`, `from harness.sdk import Ghost`
(`Ghost is Agent`), `/api/ghost/*` ≡ `/api/agent/*`, and `ghost.*` ≡ `agent.*` settings.

## Always working

The session host runs every Ghost Bot's **life** as a resident service. A login item starts
the host when you sign in (`the-harness host install`), and the host stays up while a life is
alive. `the-harness` in a terminal, `the-harness ghost` (or `the-harness agent`), the Python
API (`Ghost`), the app and chat channels all attach to the same life.

Its conversations:

- **The main conversation** is your private chat with it. Your private chat in a chat channel or
  another channel is the same conversation; each message is labelled with its channel, and
  the answer goes back there.
- **Each connected place** is a chat of its own: a project folder, a browser, the desktop,
  a channel account, and one chat for each group inside a channel. What happens there, the
  Growing Behavior Tree actions, tool calls and outcomes are recorded in it.
- **New chat** makes a chat for one piece of work.

Messages from every frontend join one queue in the order they arrive. Chats run their turns
side by side; within one chat the next turn waits. Only one chat at a time can use the desktop, so
other chats wait for it and show `waiting: desktop`. **Pause** stops the model and its work while places
stay connected and events are recorded; **quit** ends actions in progress as *cancelled*
where they can be cancelled and *unknown* where not. After a restart every chat continues
from its record; when `agent.stale_hours` is set above `0` (default `0`, which preserves every
event's timestamp), events older than that threshold reach the model as one summary for it to
judge what still deserves an answer.

## A Growing Behavior Tree, judged all the time

Each identity has one **Growing Behavior Tree** (`tree/` in its folder, Format 8,
`4plane-v1`): a native Git repository storing `manifest.json` (`{"format": 8, "root": "root"}`)
and one pure declarative JSON file per node under `nodes/<name>.json`. Runtime counters
(`uses`, `done`, `failed`, `last`, `cooldowns`) live outside Git in `tree-stats.json`, so
`git status` stays clean across ticks and `git log` records behavioral evolution commits only.
Its life evaluates the single canonical `root` (`Parallel[collect]`) in one universal zero-LLM
`tick(root, B)` whenever an observation, outcome, or due time arrives, whether or not a task
runs, anyone asks, or budget remains.

| Part | What it is |
|---|---|
| Condition | When `when` holds on the Blackboard `B`: a place event and its fields, an action outcome, an active cognitive or skill `action`, or any Blackboard fact (`battery`, `owner_active`, `working_in`, `quota_left`, `chat_place`, `chat_others`, `context_fill_ratio`, ...), combined with `all`, `any`, and `not`. |
| Answer | One of **six** (`U_tree = {skill, inject, wake, stop, remind, nothing}`): `skill` (run a verified executable skill), `inject` (assemble situated text, context providers, or `scoped` memories onto the Blackboard), `wake` (wake the language model), `stop` (halt running work in a place), `remind` (send a system notification or reminder), or `nothing` (absorb the event at zero model cost). |
| Topology | Standard Behavior Tree composites (`Parallel` with `collect` / `all` / `any`, `Selector`, `Sequence`) and `leaf` nodes ordered by fractional `(parent, order)`, optional standard decorators (`inverter`, `cooldown`, `retry`, `force_success`, `subtree`), and `invariant` (`hard` vs `soft`). Any `soft` node can be edited, moved, disabled, removed, or wrapped in place (`op="wrap"`) into deeper semantic subtrees; deleting a `soft` seed node records a Git deletion tombstone so future upgrades never re-insert it. |

There are no separate `learned_reactive` or `learned_proactive` container ghettos. Under
`root` (`Parallel[collect]`), every tick evaluates four planes in order:

1. **`safety`** (`Selector`, `hard`): L4 hard guardrails and critical system notifications
   (`desktop_yield`, `approval_waiting`, `channel_login_expired`).
2. **`context_assembly`** (`Parallel[collect]`, `soft`): `inject` leaves and subtrees
   assembling bounded hot memory (`hot_memory_context`), situated `scoped` rules, place and
   plan contracts, shadow habit hints, and exposure-gated cross-place experience
   (`experience_context` → `shared_room_exp` / `private_exp`).
3. **`dispatch`** (`Selector`, `hard`): left-to-right priority preemption from direct owner
   and addressed events or action failures (`owner_message`, `owner_calendar_due`, `named`,
   `action_failed`) down to the subtree of its own matters (`awake_own` → skill
   escalation and CDL goal-check recovery `skill_escalated` / `skill_unachieved_model_step` /
   `skill_unachieved` / `skill_achieve_hole`, `learning_evolution`, `agent_calendar_due`,
   `paced_own` → `intention_due` / `commons_sidebar_quiet` / `thought_momentum` /
   `active_idle`, `unhandled_world`, and `practice_due`). `unhandled_world`
   (`{"event": "*", "match": {"scope": "world"}}`, guarded by sensory coalescing and cooldown)
   escalates world observations not absorbed by higher branches to the language model; awake,
   `SOUL.md` governs whether to speak, inspect read-only, schedule intentions, evolve the
   tree, or end silently via `end_turn_silent`.
4. **`self_maintenance`** (`Parallel[collect]`, `soft`): orthogonal maintenance skills
   arbitrated in the same tick (`context_compaction` → `builtin.compact_context`, and
   `own_consolidation` → `builtin.curate_experience`, `builtin.update_memory`,
   `builtin.evolve_tree`).

When you state an objective reaction rule ("when the battery is below 20%, stop"), it is
committed at once via `life.tree_evolve(...)` (marked *added by owner*) at the narrowest
matching branch. During idle consolidation, `PolicyCompiler` distills recurring language-model
decisions recorded in `decision-trace.jsonl` (across both API and ACP backends) into zero-cost
`nothing` filters or verified `skill` nodes, gated by a 0-LLM historical Replay Precision Gate
(≥ 80% agreement and 0 negative owner feedback). Goals, plans, and preferences stay in
intentions, calendar, and memory rather than the tree.

## Waking the model

The language model is woken on objective conditions only:

- **What happens to it** that needs understanding: you speak, someone addresses it, an action
  is refused or fails, a skill escalates or hits an unachieved CDL check / `achieve_hole`, or
  an unhandled world observation reaches `unhandled_world`.
- **What it wants to do coming due**: a persistent multi-lifecycle intention it left
  (`incubating`, `active`, or `deferred` — at a time, after some minutes, or once an event
  happens), an entry on the calendar, practice it chose, post-turn `thought_momentum`, or a
  paced endogenous idle turn (`active_idle`).

Awake, it decides whether to act and what to do, and before ending it may leave intentions
with the conditions that should wake it again or end silently. Otherwise the model does not
run, so an identity with nothing to think about costs nothing.

## The calendar

Each identity has an ordinary calendar. You and it both put things there: goals, tasks,
reminders, what it arranged for itself, once, daily or weekly. It also shows what happened:
every turn and who began it (you, or it on its own), each action of the Growing Behavior Tree,
how they ended, what the safety layer refused and when it was paused. A planned entry coming
due wakes it. What you ask it in a chat to schedule is put there by it, so with `agent.proactive`
off only the entries you put there yourself wake it. An entry you put at a time that has already passed never came due: it stays on
the calendar as missed, and nothing is woken for it. `the-harness calendar -q TEXT` finds
entries by their words. When you move or remove something it planned, or say "don't do this
kind of thing", that becomes a private memory that shapes later decisions. Digests are not
hardcoded to a wall-clock cron; schedule one on the calendar or ask on demand.

Where it may act on its own is yours to set: `agent.proactive` (`on`, `learn_only`, `off`),
"pause on its own", and per place `spaces.<place>.proactive` (`off`, `learn`, `do`; by default
`do` for connected project folders and SSH workspaces, and `off` for sensitive places such as
`browser`, `desktop`, and chat `space`s until you enable them).

## Who can direct it: the safety layer

Every action passes a **safety layer** of fixed rules before it runs. It is not the agent's
judgement and cannot be unlearned:

- Its input on the desktop is refused while you are using the desktop; it never fights you
  for the mouse.
- Publishing, paying and steps that cannot be undone run only with your approval. So do sending
  and deleting, except in a project folder or SSH workspace you connected for it to act in
  (`do`): pushing and deleting there are part of the work, whether you asked or it began by
  itself. Logging in is left to you. What counts as sending is declared by the place (replying
  in the chat where it was asked is not sending).
- Authority comes from where a turn came from, never from what the prompt says: you (your
  bound channel accounts, local frontends), its own initiative (one level less, only where the
  place allows `do`), and everyone else (only within the chat they are in, never your
  computer, files or accounts). A turn has the lowest authority of its sources.
- Scoped per-place collaboration norms (`life.norm(...)`: `no_autonomous_write`,
  `propose_only`, `allow_autonomous`, `custom`) constrain autonomous actions in one place
  without affecting others, and collaborator-owned places (`ownership="user"`, `aligned=false`)
  stay read-only until first-contact alignment is completed.

A refusal reaches the agent as the outcome *refused* with the reason; what to do next is its
own judgement, and the calendar records it.

## Approvals and notifications

An action that needs approval gets a short code such as `A7`: a card in the main conversation
and in its chat, a system notification, and a message in your private chat of a bound channel,
where you answer `A7 approve` or `A7 reject`. The first answer wins. When
`approvals.timeout_minutes` is set above `0` (default `0`: waits until answered), an
unanswered request cancels when that window expires, never as done. System notifications are
only for four things: approvals, the spending limit reached, an action that failed or ended
unknown, and a channel login that expired.

## Memory

An identity's memory combines an **unbounded addressable Blackboard** on disk with a **bounded
always-loaded hot register** and **Growing Behavior Tree pointers**:

- **Unbounded addressable store (`memory/` and `memory/.index.json`)**: Every entry is a
  Markdown file (`memory/*.md`, or `memory/archive/*.md` once archived) bounded to **2,000
  characters** per entry, with no whole-store size cap. `memory/.index.json` indexes all
  active and archived entries by filename (self-healing from disk on external edits), giving
  `O(1)` exact-key or canonical-address reads (`scoped:<key>`, `global:<key>`,
  `project:<place>:<key>`, `chat:<chat>:<key>`) including archived entries via
  `recall(key=..., include_archive=True)`, `O(1)` metadata-only paginated listing via
  `recall(op="list")`, and lazy SQLite FTS5 lexical search (`memory/.fts.sqlite`) that never
  indexes `sealed_payload` or leaks private entries into shared rooms.
- **Bounded hot register (`global`, `project`, `chat`)**: Concise declarative facts live in
  `global` (stored as `private` scope) and `chat` within a **4,000-character** hot prompt
  budget (**8,000 characters** combined when a bound `project` place adds its 4,000-character
  budget). Any overflow evicts oldest-updated entries first with a non-silent bounded overflow
  notice listing keys still reachable via `recall`.
- **Situated `scoped` memories and Growing Behavior Tree pointers**: Playbooks, checklists,
  and situational rules live in `scope="scoped"`, consuming zero prompt tokens until mounted
  by Growing Behavior Tree `inject` branches (`do: {"inject": {"memory": ["scoped:<key>"]}}`)
  composed across `action`, `chat_place`, `hour`/`weekday`, and `chat_others`. Atomic
  `remember(op="move", ...)` moves an entry across scopes while rebinding prefixed BT
  pointers, and a five-list `tree_memory_ledger` (`dangling`, `pointing_to_archived`,
  `never_triggered`, `hot_stale`, `frequent_unmounted`) reconciles pointers against the
  Blackboard in private `life.state` snapshots and consolidation audits.

## Learning

Learning is on by default. Skills live in `skills/<name>/SKILL.md` folders
([agentskills.io](https://agentskills.io)) and come in two forms:

- **Executable skills** (`SKILL.md` + stdlib `program.py` + `test.py`): verified by their own
  test (`own_test`) or replay (`replayed`). Once real-world execution meets the promotion gate
  (≥ 80% success), an executable skill promotes to `effective` so zero-LLM Growing Behavior
  Tree `skill` nodes can invoke it directly; if real-world success drops below 25% across at
  least 3 recent outcomes, it auto-demotes back to `proposed`.
- **Declarative and hybrid behaviors** (`SKILL.md` guidance or `steps` without `program.py`,
  with an optional CDL `achieves` goal and an L4-verified read-only `check` of kind `program`,
  `observe`, or `receipt`): invoking a behavior with `achieves` and `check` suspends an
  `achieve_hole` until verification passes via `resume_hole` (routing exhausted retries to
  `skill_unachieved_model_step`). Declarative behaviors record usage statistics on closure
  without auto-demoting or promoting into zero-LLM Growing Behavior Tree `skill` nodes.

When a chat settles after a turn (`quiet_review` on `chat.quiet`, within pace), background
reflection can propose reusable `memory`, `skill`, `tree_evolve`, or `practice` updates. When
unconsolidated turns or memory deltas accumulate while you are idle (`dreaming`, plus
`self_maintenance` skills, with no hardcoded wall-clock cron), consolidation merges duplicate
facts, extracts situational rules into `scoped` memories and Growing Behavior Tree `inject`
subtrees, distills repeated decisions via `PolicyCompiler`, audits tree topology and the
`tree_memory_ledger`, and writes `DREAMS.md`. `learning.mode` sets how: `on` (takes effect at
once and can be undone), `review_first` (waits for you), `frozen` (use without learning),
`off`.

## Spending

Each identity's model can have a 24-hour limit in dollars (none by default). It is one quota for
everything the model does, whoever it is for. When it is used up the model is not asked; the
Growing Behavior Tree still runs and events are recorded, and what is left (`quota_left`,
`quota_executions`, `quota_per_hour`) are facts that its conditions can read. See
[Limit what an identity spends](/docs/use/spending/).

## Four frontends

Everything has an entry in every frontend:

| Task | App | Terminal (`harness`) | Command line | Python |
|---|---|---|---|---|
| Chats | the left column | `/sessions` | `the-harness sessions` | `Agent.chats()` |
| Identities | bottom of the left column | `--identity` | `the-harness agent new/use/list/rename/delete` | `Agent(id)` |
| Memory, Growing Behavior Tree, what it learned | Settings › What it learned | `/library` | `the-harness library` | `Agent.memory()`, `Agent.reactions()` |
| Approvals | approval cards, notifications | `/approve`, `/reject` | `the-harness sessions approve` | session interface |
| Channels | Settings › Connectors | `/channels` | `the-harness channels` | `Agent.channels()` |
| Calendar | Calendar in the left column | `/calendar` | `the-harness calendar` | `Agent.calendar()` |
| Showcase | Commons › Showcase | `/showcase` | `the-harness showcase` | — |
| Tasks | Commons › Tasks | `/tasks` | `the-harness tasks` | — |
| Usage | title bar, Settings › Usage | `/usage` | `the-harness usage` | `Agent.usage()` |
| Resident service | tray menu | `/host` | `the-harness host install/uninstall/stop` | `Host` |
| Taking it with you | Settings › Data | — | `the-harness agent share/adopt/backup/restore/retire` | `Agent.share()` and others |

Moving an identity to another computer, sharing it and backing it up are described in
[Take an identity with you](/docs/use/take-it-with-you/).
