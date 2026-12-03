---
title: "Ghost Bot (resident agent)"
description: "How a Harness Ghost Bot keeps working autonomously across the four-layer loop: a resident service, a 22-node zero-cron Behavior Tree judged at zero model cost, pure-trait SOUL.md-governed System 2 wakes, a System 2 -> System 1 PolicyCompiler, a safety layer with scoped collaboration norms, approvals, and four frontends."
---

A **Ghost Bot** ([Keep Ghost Bot identities](/docs/use/identities/)) is not an app you open
and close. Once installed it keeps working across the four-layer architecture (language model,
programs and learned policies, reactive layer, safety layer): it watches the places you
connect, answers what happens there, compiles recurring decisions into zero-cost reflexes,
and learns within its budget. The app, the terminal (`the-harness` / `harness`) and chat
channels attach to the same resident life; closing them changes nothing.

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
  reactions, actions and outcomes are recorded in it.
- **New chat** makes a chat for one piece of work.

Messages from every frontend join one queue in the order they arrive. Chats run their turns
side by side; within one chat the next turn waits. Only one chat at a time can use the desktop, so
other chats wait for it and show `waiting: desktop`. **Pause** stops the model and its work while places
stay connected and events are recorded; **quit** ends actions in progress as *cancelled*
where they can be cancelled and *unknown* where not. After a restart every chat continues
from its record, and events older than `agent.stale_hours` (6) reach the model as one summary
for it to judge what still deserves an answer.

## A tree of reactions, judged all the time

Each identity has one **tree of reactions** (`reactions.json` in its folder). Its life judges
the tree from the root whenever something changes or a time comes, whether or not a task
runs, anyone asks or budget is left. A node has three parts:

| Part | What it is |
|---|---|
| Condition | When it takes over: an event of a place and its fields, an outcome, a fact of the moment (`battery`, `owner_active`, `working_in`, `asleep`), or all / any / not of these. A situation also says when it is over. |
| Answer | One of five: call a skill, wake the model, stop, remind you, or nothing. |
| Position | The node it hangs under and its place there. An earlier node interrupts what a later one does. |

Twenty-two minimal zero-cron core nodes (`T_0`, format 5: 6 gate/slot containers + 16 leaves)
ship with every Ghost Bot and can be disabled by the owner, never deleted. They are structured
in three priority tiers: immediate protection and critical alerts (`desktop_yield`,
`approval_waiting`, `channel_login_expired`, `sleep_notice`), owner and passive reactive
handling (`owner_message`, `owner_calendar_due`, `learned_reactive`, `named`, `action_failed`),
and the own-budget cut-set (`awake_own` → `deferred_wakeup`, `learning_evolution`,
`proactive_act`, `practice_due`). At the bottom of `proactive_wakes`, `unhandled_world`
(`{"event": "*", "match": {"scope": "world"}}`, guarded by sensory coalescing and cooldown)
escalates any world observation not already absorbed by compiled reflexes in
`learned_reactive` / `learned_proactive` to System 2, and `idle_recheck` (`world.idle`,
exponentially backed off on quiet wakes and reset on activity) handles endogenous idle
re-evaluation. Awake, pure-trait `SOUL.md` acts as the first-class decision prior (speaking,
read-only inspection, scheduling, evolving the tree, or ending silently with `end_turn_silent` /
`<done>` are all equal choices).

When you describe a reaction that must happen even while it is passive ("when the battery is
below 20%, stop"), it becomes a node at once via `life.tree_evolve(...)`, marked *added by
owner*, under the branch it fits best. Recurring System 2 decisions recorded in
`decision-trace.jsonl` are distilled by `PolicyCompiler` (across both API and ACP backends)
during idle consolidation into zero-cost `nothing` filters or verified `skill` reflexes, gated
by a 0-LLM historical Replay Precision Gate (≥ 80% agreement and 0 negative owner feedback).
Goals, plans and preferences belong in intentions, calendar and memory rather than the tree.

## Waking the model

The model is woken on objective conditions only:

- **What happens to it** that needs understanding: you speak, someone names it, an action is
  refused or fails, or an unhandled world observation passes through the tree.
- **What it wants to do coming due**: a persistent multi-lifecycle intention it left
  (`incubating`, `active`, or `deferred` — at a time, after some minutes, or once an event
  happens), an entry on the calendar, practice it chose, or an exponentially backed-off
  endogenous idle re-evaluation (`world.idle`).

Awake, it decides whether to do something and what, and before it ends it may leave intentions
with the conditions that should wake it again or end silently. Otherwise the model does not
run, so an identity with nothing to think about costs nothing.

## The calendar

Each identity has an ordinary calendar. You and it both put things there: goals, tasks,
reminders, what it arranged for itself, once, daily or weekly. It also shows what happened:
every turn and who began it (you, or it on its own), each reaction of the tree, how they
ended, what the safety layer refused and when it was asleep. A planned entry coming due wakes
it. An entry you put at a time that has already passed never came due: it stays on the
calendar as missed, and nothing is woken for it. `the-harness calendar -q TEXT` finds entries by
their words. When you move or remove something it planned, or say "don't do this kind of thing", that
becomes a private memory that shapes later decisions. Digests are not hardcoded to a wall-clock
cron; schedule one on the calendar or ask on demand.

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
where you answer `A7 approve` or `A7 reject`. The first answer wins. Unanswered for
`approvals.timeout_minutes` (30) it ends as *cancelled*, never as done. System notifications
are only for four things: approvals, the spending limit reached, an action that failed or
ended unknown, and a channel login that expired.

## Learning

Learning is on by default. A skill is a folder compatible with `SKILL.md`
([agentskills.io](https://agentskills.io)) that also holds a program and its test. Each skill
has an evidence level: *proposed*, *own test passed*, *replay passed*, *effective* (5 uses
with at least 80% done, or a better score where an environment is scored). Where actions have
outside consequences, a new skill is called only by the model by hand, and the tree calls it
only once it is effective.

When a chat has been quiet after a turn (`chat.quiet`, within pace), a restart-safe background
review proposes at most one thing: a skill (its own test runs first), a reaction, a memory, or
practice. When unconsolidated experience accumulates while the owner is idle
(`learning.consolidate_ready` → `dreaming`, with no hardcoded wall-clock cron), consolidation
merges duplicates, archives unused entries, distills repeated System 2 decisions via
`PolicyCompiler`, audits the reaction tree, and writes `DREAMS.md`. `learning.mode` sets how:
`on` (takes effect at once and can be undone), `review_first` (waits for you), `frozen` (use
without learning), `off`.

## Spending

Each identity has a daily budget, `agent.daily_budget` ($2), reset at 0:00, and
`agent.reserve` ($0.50) of it is kept for your matters: your messages, mentions and work after
your approvals. Its own work spends the rest, paced over the money and hours left today. When
that is gone it is asleep: the tree still runs, events are recorded, you can still wake it,
and the rest waits for 0:00. See [Limit what an identity spends](/docs/use/spending/).

## Four frontends

Everything has an entry in every frontend:

| Task | App | Terminal (`harness`) | Command line | Python |
|---|---|---|---|---|
| Chats | the left column | `/sessions` | `the-harness sessions` | `Agent.chats()` |
| Identities | bottom of the left column | `--identity` | `the-harness agent new/use/list/rename/delete` | `Agent(id)` |
| Memory, reactions, what it learned | Settings › What it learned | `/library` | `the-harness library` | `Agent.memory()`, `Agent.reactions()` |
| Approvals | approval cards, notifications | `/approve`, `/reject` | `the-harness sessions approve` | session interface |
| Channels | Settings › Connectors | `/channels` | `the-harness channels` | `Agent.channels()` |
| Calendar | Calendar in the left column | `/calendar` | `the-harness calendar` | `Agent.calendar()` |
| Usage | title bar, Settings › Usage | `/usage` | `the-harness usage` | `Agent.usage()` |
| Resident service | tray menu | `/host` | `the-harness host install/uninstall/stop` | `Host` |
| Taking it with you | Settings › Data | — | `the-harness agent share/adopt/backup/restore/retire` | `Agent.share()` and others |

Moving an identity to another computer, sharing it and backing it up are described in
[Take an identity with you](/docs/use/take-it-with-you/).
