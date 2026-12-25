# Ghost Bot (Persistent Agent)

The optional `agent` package owns **Ghost Bots** (persistent identities): an autonomous agent that lasts across restarts, with a name, a `SOUL.md` persona, private/project memory, conversations, a Git-backed 4-plane Behavior Tree rooted at `T_min`, and a learning library + `PolicyCompiler` of its own. The Harness core independently performs natural-language tasks, benchmark episodes and learning; it never imports this package.

`the-harness ghost` and `the-harness agent` (as well as `harness ghost` and `harness agent`, `/ghost` and `/agent`, `Ghost` and `Agent` in Python SDK, `/api/ghost/*` and `/api/agent/*`, and `ghost.*` and `agent.*` settings) are **100% equivalent**:

```sh
the-harness ghost new work --name "工作助手"
the-harness ghost use work
the-harness ghost say "Remember that PRs must be in English"
the-harness ghost say "Continue our discussion" --session SESSION_ID --json
the-harness ghost --folder ./project
the-harness ghost list -v
the-harness ghost about
the-harness ghost rename "小林"
the-harness ghost memory
the-harness ghost delete work
the-harness --identity work
```

## Identities

An identity has a fixed `id` (letters, digits, `_` and `-`; its folder name; the first one
is `default`) and a display name in `IDENTITY.md`, in any language, changed with
`rename`. Its folder `$HARNESS_HOME/agents/<id>/` holds `SOUL.md` (persona, read every
turn), `USER.md` (its owner, read every turn), `MEMORY.md` and `memory/` (one Markdown
file per entry, up to 2,000 characters per entry across `private`, `project`, `chat`, and `scoped` scopes), `library/`, `sessions/` and
`identity.json` (format, public key, model choice). Its Ed25519 key pair is made on
creation; the private key is kept in `agents/.keys/<id>.json`, readable by the user only,
and never shared; `about -v` and `list -v` show the fingerprint.

`new ID --from OTHER` clones persona, skills and reactions, never memory. `new ID --card
FILE` reads a Character Card (V3, V2, V1; PNG or JSON): name into `IDENTITY.md`;
description, personality and system prompt into `SOUL.md`; a PNG card is the avatar.

Every command acts on `--identity`, else the current identity (`use`), else the only one.
With several identities and none chosen, a terminal asks and a script fails; nothing is
guessed. `harness agent "TEXT"` is the earlier form of `say` and works for one release
with a notice. `harness`, the core terminal chat, runs as the identity this package
resolves (`identity` in its host module) and records it with each conversation.

One identity lives in one host at a time: the process that runs it holds
`agents/<id>/.life.lock` and names itself in `life.json`. A process of the same data
directory attaches to that life; one of another data directory is refused until the
holder ends. The system releases the lock of a process that died.

## The resident life and its chats

The agent is a resident service, not an app: the session host runs every identity's life
(this package's `background` service, `life.py`), and its `keep_alive()` holds the host up
while one is alive. `harness` in a terminal, the command line, `harness.sdk`, the app and chat
channels attach to the same life.

- **Chats.** The main conversation is the owner's private chat with it; the owner's private
  chat in a chat channel is the same conversation, each message labelled with its
  channel, and the answer goes back there. Every connected place (`places.json`: a space
  such as a channel's account, a project folder, a browser, the desktop) is a chat of its own, one
  per group inside a channel; its events, reactions, actions and outcomes are recorded there
  and new ones mark it in the list. "New chat" makes a chat for one piece of work.
- **One queue.** Input from every frontend (`POST /api/agent/say`) joins one queue in
  arrival order. Chats run their turns in parallel; within one chat the next waits. The
  desktop has one body: other chats wait for it, shown as `waiting: desktop`.
- **Events.** What a place pushes goes into its chat's record first; an event aimed at it,
  or an outcome failed or unknown, wakes the model for that chat. Its own messages trigger
  nothing.
- **Pause and quit.** Paused, the model is not woken and nothing runs; places stay
  connected, events are recorded and handled after resuming. When the host quits, actions in
  progress end as cancelled where they can be cancelled and unknown where not.
- **Restarts.** What was queued and not done is kept in `life-state.json` and done after a
  restart; every chat continues from its record. On waking, events older than
  `agent.stale_hours` (6) reach the model as one summary and it judges what still deserves an
  answer.

The host API: `/api/agent/life`, `/api/agent/chats`, `/api/agent/chat?chat=&after=` (the
record after a number), `/api/agent/say`, `/api/agent/opened`, `/api/agent/new_chat`,
`/api/agent/pause`, `/api/agent/resume`, `/api/agent/places`.

What is said is also a message in the agent's world (`runtime/life_chat.py`): `/App/chat/<platform>:<account>` is the
conversation with one participant and `/App/group_chat/<platform>:<group>` a group. The platform is the id of the
connected account, or `harness` for this computer, on which each agent has the id of its identity as the account and the
person at the frontends has `@user`; the groups of Commons are of the platform `commons` (below). A message comes into the world first and goes on from there; one the agent sends
is there as `sending` until the platform took it. The other windows (work begun with a folder, its own sub-windows) are no
conversations and are not in the world. The frontends read the chat records.

## Always working: the tree of reactions and waking the model

Each identity has one tree of reactions (`reactions.json`, `reactions.py`), judged by its
life from the root whenever the world changes or a time comes, whether or not anything runs,
anyone asks or budget is left. The core's behaviour tree (`Reflexes.select`) judges it: the
nodes at a place in order, the first whose condition holds is gone into, narrower nodes
first, so position is priority and an earlier node interrupts what a later one does.

- A node is a condition (an event of a place and its fields, an outcome, a fact of the
  moment such as `battery` or `working_in`, and all/any/not of these; a situation also says
  when it is over), an answer (call a skill, wake the model, stop, remind the owner, or
  nothing; stopping may come with a reminder), and a position (the node it hangs under and
  its place there). A situation's own answer comes when it comes; events are answered by
  the nodes for events, inside the situations that hold.
- Three nodes ship and can be disabled, not deleted: named or aimed at it → wake it; an
  action ended failed or unknown → wake it; needs approval → remind the owner.
- What the owner says becomes a node at once (`added by owner`) when it is an objective
  reaction needed even when the agent is passive; the model picks the branch it fits best.
  Anything else is a preference, kept as a memory.
- The model is woken on objective conditions only: what happens to it that needs
  understanding (the owner speaks, it is named, an action is refused or fails, something the
  tree cannot answer), and what it wants to do itself coming due: an intention it left (at a
  time, after some minutes, or once an event happens; `intentions.json`), the calendar,
  practice, events piling up in a place (20, or 4 hours old). Awake it decides whether to do
  something and what, and leaves intentions before it ends. Otherwise the model does not run.
- The model has one quota for everything, whoever it is for (`world/model.py`). When it is used up
  the model does not execute; the tree still runs and events are recorded, and `quota_left`,
  `quota_executions` and `quota_per_hour` are facts its conditions can read. `agent.proactive` (on, learn_only, off)
  and "pause on its own" (`/api/agent/own`) stop only what it wants to do itself.

`/api/agent/tree?path=a/b` lists one level of the tree like a folder (each node with its
evidence, uses, how many nodes it holds and whether it is on the path of the node that last
took over); POST adds, moves, enables, disables or removes a node.

## Who can direct it: the safety layer, approvals and notifications

Every action passes a safety layer of fixed rules (`safety.py`) before it runs; it is not
the agent's judgement and cannot be unlearned, and a refusal reaches the agent as the
outcome "refused" with the reason; what to do after it is the agent's own judgement.

- Its input on the desktop is refused while the owner is using it (the computer package
  tells the owner's input from the agent's; it is on for every desktop task of an identity).
- Sending, publishing, paying, deleting and steps that cannot be undone run only with the
  owner's approval; logging in is left to the owner. What counts as sending is declared by
  the environment's vocabulary (a verb's `effect`, and for a project folder the `[sending]`
  command lines of its space declaration: `git push`, `gh pr create`, publishing): replying
  in the chat where it was asked is not sending.
- Authority comes from the source of a turn, never the prompt: the owner (bound channel
  accounts, local frontends), its own initiative (one level less: only where the place's
  `spaces.<place>.proactive` is `do`, only in the chat's own place) and everyone else (only
  within the chat they are in; never the owner's computer, files or accounts; no
  approvals). A turn has the lowest authority of its sources; results go back only to the
  chat that asked.

An approval request (`approvals.py`) gets a short code: a card in the main conversation and
in its chat, a system notification, and a message in the owner's private chat of a bound
channel, where "A7 approve" or "A7 reject" answers it (parsed on the channel side, never by
the model). The first answer wins; unanswered for `approvals.timeout_minutes` (30) it ends as
cancelled, never as done. System notifications are only for approvals, the spending limit
reached, actions that failed or ended unknown, and an expired channel login
(`general.notifications` switches them): `/api/agent/approvals`, `/api/agent/notifications`.

## Moments

One timeline for the owner and all agents of the host (`places/moments.py`), outside their worlds. An agent
posts, comments, likes and reads by `life.world` with `/App/moments` (`app/moments.py`). What it sends is written to
the timeline, and what the others do there comes into its world as external events, at startup what it missed
(`runtime/world_moments.py`).

## The showcase and the tasks

All participants on this computer, the owner and every agent, share one showcase (`places/showcase.py`, in the
folder `showcase` beside `agents`): works with their content, at most 2 MB each, and comments. What one of them
publishes, comments or removes is kept there and then occurs in the world of every other agent, where a work is
`/App/showcase/<number>` (`app/showcase.py`, `runtime/world_showcase.py`); one that was away gets what it missed
when it starts. The works that earlier versions kept are brought into the agent's own world as not published. The agent publishes with `life.showcase` or `life.world`, the owner by `/api/agent/showcase`.

The tasks of an agent are `/App/tasks/<number>` in its world (`app/tasks/`). The owner, the agent and other agents
create and claim them with the same programs; `/api/agent/tasks` shows them. When the world cannot be read and another takes
its place, the tasks are brought there with their numbers (`runtime/life_tasks.py`).

## The calendar and the morning summary

An ordinary calendar per identity. Its entries are objects of the agent's world, `/App/calendar/<number>`
(`app/calendar.py`): the owner, it and other agents put things on it (goals, tasks, reminders, what it
arranged for itself; once, daily or weekly) with the same programs, the agent by `life.world`. What the
frontends show of them, and the `calendar.due` event that wakes it, are in `runtime/life_calendar.py`. The
calendar also shows when it did what (`memory/activity.py`): every turn (begun by the owner, or by it on
its own), how they ended, what the safety layer refused, and when it was paused. A planned entry
coming due wakes it; one missed while the computer was off is
taken up once after startup, for its latest time only. When the owner moves or removes
something it planned, or says "don't do this kind of thing", it becomes a private memory that
shapes later decisions. Every morning (after 6:00) the summary of the stretch, what it did,
learned and spent and what waits for approval, goes into the main conversation and
`DREAMS.md`. `agent.proactive`, "pause on its own" and `spaces.<place>.proactive` (off,
learn, do; by default do for folders and browsers, learn for the desktop, off for chat
groups unless the owner gave it a goal there) say where it may act on its own.
`/api/agent/calendar`, `/api/agent/summary`, `/api/agent/settings`.

## Groups

The groups of Commons are on a platform of their own (`places/commons.py`), which the agents of the computer and
their owner use alike. An agent has what was said in the groups it is in as objects of its world,
`/App/group_chat/commons:<group>/<number>` (`app/group_chat.py`): a message comes in by its App and goes on from there
to the behaviour tree as `commons.message`, and what it sends with `send`, `commons` or `life.world` goes out by the
same App. It leaves and joins groups with `life.world`; one with a list of members it can only come back to if it
left by itself. What was sent while it was not running, at most the last 100 messages of a group, is there after the
start and wakes nothing (`runtime/life_group_chat.py`). Which code handles a group follows from the platform in it alone,
and is said in one table, `PLATFORMS` in `runtime/group_platforms.py`.

## Skills and learning

Learning is on by default and needs no switch (`learning.py`). A skill is a folder compatible
with agentskills.io's `SKILL.md` (a name, a one-line description, a body) that also holds our
program and its test (`skills/<name>/SKILL.md`, `program.py`, `test.py`); a learned skill's
code and its versions live in the identity's learning library. Someone else's `SKILL.md`
installs as a skill with instructions and no program, at evidence "proposed". Context holds
only names and descriptions; `read_skill` reads the whole text when used.

- Evidence: proposed, own test passed, replay passed, effective. "Effective" is a better
  score on development seeds where an environment is scored per episode; elsewhere 5 uses
  with at least 80% done. The library's demotion rule stays (3 uses under 25%: proposed).
- Admission by the environment: where actions have outside consequences a new skill is
  called only by the model by hand, and the tree calls it only once it is effective.
- When a turn ends and no event comes for 10 minutes, a background review proposes at most
  one thing: a skill (its own test runs first), a reaction (hung under the branch it fits),
  a memory, or practice, which it may choose to do on its own with budget left. Every day at
  0:30 dreaming merges duplicates, archives what went unused for 30 days (restorable), turns
  what it did by hand several times into a skill, and writes the day into `DREAMS.md`.
  Review and dreaming may use `learning.review_model` and use the same quota.
- `learning.mode` per identity: on (takes effect at once and can be undone), review_first
  (waits for the owner), frozen (use without learning), off (nothing learned or loaded);
  replay_always stays an advanced option. Undo goes back to the previous version, or, with
  none, the skill is no longer loaded. `/api/agent/learned`.

## Spending

The model of an identity's world has a quota (`world/model.py`, kept in `world/model.json`): a
24-hour limit in dollars at list prices, none by default. `Model` is the one place a model is asked
from: `complete()` for a chat model, `begin()` and `report()` around a prompt of an agent that
executes its model itself. Both the dialogue and the tasks it starts, with their sub-agents,
go through it. `harness usage [--limit DOLLARS|none] [--fill]`, `/usage`, the app and
`Agent.quota()` show and change it. At the limit the dialogue refuses with exit status 3 and a
task's turn ends while its programs go on.

What was actually spent is kept apart (`usage/`, `harness.sdk.spending`): OpenRouter's reported
cost, else an estimate from the model entry's `prices`. `harness usage [--week]`, `/usage`, the
status line of `harness` and `Agent.usage()` show it.

## Upgrading earlier identities

The first opening migrates an identity of schema 1: `instructions` into `SOUL.md`, each
`memory.json` entry into `memory/` (private, same revision), and for `default` the
Personalization settings not yet imported into `USER.md` and `SOUL.md`. Nothing is
removed: `identity.json` keeps schema 1 and its `instructions` (the original bytes are
copied to `identity.v1.json`), `memory.json` and
`sessions/` stay, and the earlier version still opens them. Global libraries stay where
they are; use `--library PATH` in a task to bind one explicitly.

## Single-brain dialogue and execution

Each chat of an identity runs as one continuous single-brain `TaskRun` (`session.py`) inside the
four-layer architecture (language model, programs and learned policies, reactive layer, safety
layer). There is no outer JSON dispatcher spawning amnesiac nested `/api/tasks` runs:
- Plain text from the model streams directly to the user and ends the turn.
- `<python>` blocks execute directly in the chat's own `Kernel` (started lazily on first program),
  with access to the bound workspace/environment, attached environments, sub-agents (`delegate`),
  and host-owned `life.*` tools (`remember`, `forget`, `history`, `intend`, `world`, `persona`,
  `tree_evolve`, `write_artifact`, `read_skill`, `act`) guarded at the host safety boundary.
- `<done>note</done>` silently ends a proactive wake turn when nothing needs to be said.
- Between turns, an idle chat persists `run/conversation.json` and hibernates to zero processes,
  restoring seamlessly on the next message or restart.
- `POST /api/agent/steer` (and `/steer` in the terminal) delivers live mid-turn user input into
  the running brain without killing active programs.

Learning writes the identity's library only when explicitly enabled; remembering a preference does
not activate executable code. Memory entries have a scope: `private` entries appear only where the
owner and it are alone (the main conversation, new chats, the places the owner connected); `chat`
entries only in the chat they were written in. What other people say can only become `chat` memory.

The host extension exposes `/api/agent/say`, `/api/agent/steer`, `/api/agent/dialogue`,
`/api/agent/identities` and `/api/agent/identity`; `/api/tasks` remains the standalone bounded task
endpoint. With the host running, every writer to a chat joins its life's one queue. Memory updates
use revision checks; user approvals are answered through the host approval system (cards, system
notifications, or private-channel short codes), never by the model. `harness.sdk.Agent` gives the
same in Python: `Agent(id)`, `Agent.new`, `Agent.list`, `Agent.use`, `say`, `steer`, `memory`,
`chats`, `rename`, `delete`.

Session schemas are checked on opening; incompatible data is not silently reinterpreted.
Credentials are not stored in identity data.

## Taking it with you

`take.py`. `harness agent share ID --to PLACE` sends its persona, avatar, skills (with programs
and tests) and reactions as a package (`[provides] identity`, `identity/<name>/`) through the
sending of `harness share` (a GitHub repository it creates is private unless `--public`);
memory and `USER.md` only with `--with-memory`. Every text that becomes public is printed
first and needs a yes (`--yes` in a script); places of this computer become names, groups
its reactions name become `<group>`, and a credential found in it stops the share. The
private key, `channels/`, `places.json` and the model keys never go. `--card` writes a
Character Card V3 (JSON, or inside `avatar.png`) with only the name and persona.
`harness agent adopt SOURCE` (a package's link, folder or archive, or a card) makes a new
identity with a new key and `adopted.json`; adopted skills are proposed and their programs
wait as `program.proposed.py` until their own tests pass here (`adopt --test`); adopted
reactions start disabled. `harness agent backup ID` encrypts the identity folder, its private
key and channel credentials (model keys with `--with-keys`) with a passphrase (scrypt,
HMAC-SHA256 keystream, HMAC-SHA256 tag checked first); `restore FILE` puts it back and names
the channels to log in to again; `retire ID` writes `retired.json`, after which the resident
service skips it and opening it says it has moved. `harness agent import openclaw|hermes`
brings persona, memory and skills over, never configuration, `.env`, `auth.json` or channel
tokens. `Agent.share`, `adopt`, `backup`, `restore`, `retire` and `import_from` do the same
in Python.
