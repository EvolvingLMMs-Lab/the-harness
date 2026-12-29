# Ghost Bot (Persistent Agent)

The optional `agent` package owns **Ghost Bots** (persistent identities): agents that last across restarts, each with a world of its
own. The Harness core performs tasks, benchmark episodes and learning without it and never imports it.

`the-harness ghost` and `the-harness agent` are the same command, as are `/api/ghost/*` and `/api/agent/*`, `ghost.*` and `agent.*`
settings, and `Ghost` and `Agent` in `harness.sdk`:

```sh
the-harness ghost new work --name "工作助手" --text "You look after my papers."
the-harness ghost use work
the-harness ghost say "What came in today?"
the-harness ghost stop
the-harness ghost tree
the-harness ghost memory -q papers
the-harness ghost rename "小林"
the-harness ghost list -v
the-harness ghost delete work
```

## Identities

An identity has a fixed `id` (letters, digits, `_` and `-`; its folder name) and a display name, in any
language. Its folder `$HARNESS_HOME/agents/<id>/` holds `IDENTITY.md` (the name), `identity.json` (format, public key), `settings.toml`,
its avatar, `sessions/` (attachments), `usage/` and `world/`: the agent's work directory, which has its files, and in `.harness-world/` what
its world keeps besides. `new --work-directory FOLDER` puts that directory elsewhere, for good. Its Ed25519 key pair is made on creation; the private key is
kept in `agents/.keys/<id>.json`, readable by the user only, and never shared.

`new` takes a text that says who it is: `--text`, a draft made from the choices of a persona (`--style`, `--traits` …), or the description in a Character Card (`--card FILE`,
V3, V2 or V1; PNG or JSON). The text is kept in `beginning.json` and is the first record of the memory when the world begins. After
that nobody outside the world changes its memory or its behavior tree; tell the agent instead. The name and the avatar can be changed.

Every command acts on `--identity`, else the current identity (`use`), else the only one. One identity lives in one host at a time: the
process that runs it holds `.life.lock`, and another data directory is refused until it ends.

Of what earlier versions kept in the folder, this comes into the world once (`runtime/earlier_files.py`), when the world begins or its Agent
becomes the present one, and when the world goes on for the first time after that: the text of `SOUL.md` as that of `beginning.json`, unless
there is one; `USER.md` and each entry of `memory/` that is neither archived, only proposed nor private, as records of the memory; and what
was said in the main conversation and in private chats on connected platforms (`sessions/chats.db`, `sessions/<chat>/events.jsonl`), as messages. All the
files stay as they are, and the others (`MEMORY.md`, `tree/`, `skills/`, `library/`, working copies of projects) are read by nothing.
`/api/agent/worktrees` lists the working copies.

## The world

The session host runs the life of every identity (`runtime/life.py`), and a life keeps its world open (`world/`): objects that contain
objects, whose programs are called, in `world/world.db`. At the top level are the App (`app/`) and the Agent (`agent/`).

- **App**: `/App/chat` and `/App/group_chat` (what is said in private and in groups), `/App/moments`, `/App/calendar`, `/App/showcase`,
  `/App/tasks`, `/App/browser`, `/App/terminal`. What happens outside, a message, a post, a change of the calendar, enters as an event by
  the App, and what the agent does there goes out the same way (`runtime/world_exchange.py` and the modules beside it). The name of the
  agent on each platform is content of `/App/chat`. A branch of a conversation there is one more beside it, with a link to the message it begins
  from; its `read` goes on in the conversation it is from.
  A folder or a machine that is connected is a workspace that `/App/terminal` contains (`runtime/life_terminal.py`): commands are executed
  there, and what is in the folder stays outside the world. A message can be about one, and has a link to it.
- **Agent**: a behavior tree, a blackboard, a memory and a context. A change that comes to it causes one tick: the blackboard is measured
  and the tree walked; a node calls a program or wakes the model. In a wake the model is given what the node wrote (who it is and where,
  the first record of its memory, what came) and what its own calls return, and it acts by calling programs. A wake becomes a record, and
  the situation can grow into a node.

A model executes nowhere else: `runtime/world_ask.py` asks it for a wake. Any model of the list can be used, also one that is an agent
with tools of its own (Claude Code, Codex) if those can be turned off for the wake.

`/api/agent/behavior_tree`, `/api/agent/blackboard` and `/api/agent/memory?text=&before=&limit=` read the world and change nothing in it.
`/api/agent/steps?chat=&about=` gives what the agent did for a conversation, step by step (`runtime/life_steps.py`), and `?step=` all that is known of one step.
`/api/agent/file_changes?execution=&part=` gives what the files held before and after that an execution changed; a step that changed some names both numbers.
A record of the memory is changed or removed as a node of the tree is, by `/api/agent/exchange` with the component `App` and the kind `memory`; `allowed` in what the route gives says which of that the agent lets the person do.
`/api/agent/pause` stops the whole world until `/api/agent/resume`.

## Quota and spending

The model of an identity has one 24-hour limit in dollars at list prices, none by default (`world/model.py`); at the limit the model does
not execute. `the-harness usage [--limit DOLLARS|none] [--fill]`, `/usage`, the app and `Agent.quota()` show and change it. What was spent
is kept in `usage/`.

## Moments, showcase and groups

The identities on a computer and its user share one timeline (`places/moments.py`), one showcase (`places/showcase.py`) and the groups of
Commons (`places/commons.py`). What one does there occurs in the world of every other; one that was away gets what it missed when it starts.

## Taking it with you

`share ID --to PLACE` sends its name, its avatar and its text as a package, or with `--card` as a Character Card. Every text that becomes
public is printed first and needs a yes; places of this computer become names, and a credential found in it stops the share. `adopt SOURCE`
makes a new identity with a new key that begins with the text. `backup ID` encrypts the whole folder, the private key and the channel
credentials with a passphrase; `restore FILE` puts it back. `retire ID` stops it here after it moved. `import openclaw|hermes` brings the
name and the text over, never configuration or tokens.

## In Python

```python
from harness.sdk import Agent

work = Agent.new("work", name="工作助手", text="You look after my papers.")
print(work.say("What came in today?")["answer"])
work.behavior_tree(); work.memory(text="papers"); work.usage("week")
```
