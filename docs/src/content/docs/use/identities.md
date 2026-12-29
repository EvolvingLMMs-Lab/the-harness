---
title: "Keep agent identities"
description: "Give the agent a name that lasts and say who it is, keep several identities apart, and choose which one a command or the terminal chat runs as."
---

An **identity** is an agent that lasts: its name, who it is, what it remembers, its
conversations and its behavior tree ([Ghost Bot](/docs/concepts/resident-agent/)). Identities come with the optional `agent` package, which `the-harness agent` installs
the first time you use it.

## The first identity

No identity is there until you make one, and the first is made like every other: the first run asks for it after the model, in the
app and in the terminal. Or make it here, and talk to it:

```sh
the-harness agent new --name "Nova"
the-harness agent say "Remember that pull requests are written in English"
the-harness agent
```

`the-harness agent say` sends one message and prints what comes back; `the-harness agent` alone reads
messages from the terminal, one line each. The earlier form `the-harness agent "TEXT"` still works for one release and tells you to use
`say`.

## An id and a name

Every identity has an **id** and a **display name**. The id uses letters, digits, `_`
and `-`, names its folder and never changes. The display name may be in any language
and changes whenever you like:

```sh
the-harness agent new work --name "工作助手"
the-harness agent rename "小林" --identity work
the-harness agent list
```

A new identity can be given a text that says who it is, with `--text "..."`. It is the first record of its memory, and the
model is given it each time it wakes. `--style`, `--disposition`, `--traits` and the other choices of a persona write such a text
(`the-harness agent new --help` lists them), and `--card FILE` takes it from a
character card (Character Card V3, V2 or V1, as `.png` or `.json`): its name, its description, personality and system
prompt, and for a PNG card the avatar. Other fields of the card are ignored.

`--work-directory FOLDER` chooses its work directory: a folder that is empty or not there yet. It stays the same from then on;
without it the work directory is `world` in the identity's own folder. `--workspace FOLDER` connects a folder it works in, `--limit`
is what its model may use in 24 hours, and `--model` and `--avatar` are its model and its look.

The app (**New partner**), the terminal chat (`/agent`, then `n`) and `the-harness agent new` have the same fields and make the same agent.

## Which identity a command uses

Every command acts on one identity. `--identity ID` names it; without it the current
identity is used, which `the-harness agent use ID` chooses. When there is only one identity,
it is the one. With several and none chosen, nothing is guessed: in a terminal the
command asks which one, and in a script it fails with an error that says what to give.

```sh
the-harness agent use work
the-harness agent about
the-harness --identity work
```

`the-harness` (the terminal chat) opens the conversation of an identity too when the `agent` package is
installed: its status line shows the identity's name.

## The identity folder

Each identity lives in `$HARNESS_HOME/agents/ID/` (`~/.cache/harness/agents/ID/`):

| File | What it holds |
|---|---|
| `world/` | its world and work directory, unless another folder was chosen when it was created: its files, and in `.harness-world/` the conversations, the calendar, the workspaces, the memory and the behavior tree |
| `sessions/` | the files that were attached to messages |
| `identity.json`, `IDENTITY.md` | its public key and format, and which work directory was chosen; its name |
| `settings.toml` | its own settings |
| `places.json`, `channels/` | its accounts on chat platforms |
| `usage/` | what it spent |

The files in the work directory are yours to open. `.harness-world` there is not for editing: tell the agent, or use the app, the
terminal chat or the command line. No work directory is another one's, or inside it, or a folder that is
connected as a workspace, and one identity never sees the memory or the conversations of another.

If the disk with a work directory that was chosen is not connected, the identity is not started, and says which folder is missing.

Each identity also has a key pair, which environments use to recognise it. The private
key is kept next to the folders, readable only by you, and never goes into a share. You
never manage it; `the-harness agent about -v` shows its fingerprint.

## One identity lives in one place

An identity runs in one session host at a time. A second terminal or the app on the same
computer and data directory joins the same identity; opening it from another data
directory while the first still runs is refused, with the process and directory that
hold it. When that process ends, even by a crash, the identity is free again.

## Identities from an earlier version

The first time an identity of an earlier version goes on in this one, what it had comes into its world: what the two of you
said in the main conversation, with the attachments, what it was told in private chats on connected platforms, its memory, the text of `SOUL.md` and `USER.md`,
its calendar, its subscriptions, and the folders and machines that were connected, as [workspaces](/docs/concepts/resident-agent/#workspaces).

Its files come into the work directory. If its settings named another folder for them, they are copied from there; that folder
stays as it is and is not the agent's any more. To let the agent go on working in it, connect it as a workspace.

Other chats with it, groups, tool calls, its earlier behavior tree and its skills are not brought. The files stay as they are.

## Delete an identity

```sh
the-harness agent delete work
```

It says what goes and asks you to type the id; a script gives
`--yes`. Deleting removes the folder, the world and the key pair and cannot be undone. In a work directory that was chosen, the agent's files stay.

## Talk to it from the command line

It is the same conversation as in the app and the terminal chat:

```bash
the-harness agent say "Tidy the notes folder"            # prints what it answers
the-harness agent say "and then the photos" --no-wait    # sends it and returns
the-harness agent say "What changed?" --workspace papers # about a workspace
the-harness agent stop                                   # stops what it is doing for the conversation, as Esc does
the-harness agent chats                                  # the main conversation, and those on connected platforms
the-harness agent branch                                 # the messages, each with its number
the-harness agent branch 12 "Try it another way"          # a branch from one of them, begun with this
the-harness agent pause                                  # stops it; what is sent waits until it goes on
the-harness agent resume
the-harness agent tree                                   # its behavior tree
the-harness agent blackboard                             # what its behavior tree judges by, as it is now
the-harness agent memory -q ferry                        # the records of its memory that hold a word
the-harness agent requests                               # what waits for your consent, and what is allowed
```

You consent in the app or in the terminal chat; no command does.

Its workspaces:

```bash
the-harness agent workspaces                             # those there are, with their state
the-harness agent workspaces connect ~/papers
the-harness agent workspaces connect ada@build:~/repo    # on a machine reached over SSH
the-harness agent workspaces show papers                 # the messages about it and its commands
the-harness agent workspaces disconnect papers
```

Stopping cuts the model call off; what was done stands. An identity's own settings are read and written with
`the-harness config ... --identity ID` ([Settings](/docs/reference/settings/#agent)).

## In Python

`harness.sdk.Agent` does the same as the commands:

```python
from harness.sdk import Agent

work = Agent.new("work", name="工作助手")
print(work.say("What do you remember about me?")["answer"])
Agent.use("work")
print(Agent().name, Agent.list())
```

`Agent()` with no id is the current identity; with several and none chosen it raises.

Everything the frontends do goes through the same methods:

```python
work = Agent("work")
work.say("and then the photos", wait=False)       # {"chat": "main", "message_id": path}
work.chat()["records"], work.chat()["live"]       # the messages, and what it does now
work.stop()
work.chats(q="ferry"); work.choose_model("openrouter/some-model", effort="high")
work.behavior_tree(); work.blackboard(); work.memory("ferry")
work.usage("week"); work.settings(); work.quota(limit=3)
work.calendar_add("Call Lin", "2026-12-01T15:00"); work.calendar_update(entry, until="2026-12-01T16:00")
work.calendar_remove(entry); work.calendar_restore()
Agent.channel_kinds(); work.channel_add("chat", dm="pairing"); work.channels()
```
