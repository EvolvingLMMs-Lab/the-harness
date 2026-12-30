---
title: "Quickstart"
description: "From install to a finished task on your own computer: connect a model, give a task, add a message while it works, and replay it."
---

This page takes you from a fresh install to a finished task. The agent works in a
background browser of its own, selected with `--workspace browser`, and never
touches your mouse, keyboard or windows. You need Python 3.11 or newer, Google Chrome, and one of these: a key for a model provider, a
model on this computer, or an agent signed in here (Claude Code, Codex, Gemini CLI, Grok and others). [Models and providers](/docs/configure/models/) lists them all.

## 1. Install and connect a model

```bash
npm install -g @lmmslab/harness   # or: pip install the-harness
the-harness --workspace browser
```

The first run looks at what is on this computer and lists it:

```text
The Harness

Model source
❯ 1. Grok   can be installed
  2. Claude Code   not installed
  3. Codex   not installed
  4. Antigravity CLI   not installed
  5. More agents…
  6. Enter a key…
  ↑ ↓ to move · Enter to choose · Esc to leave
```

Choose an available source or select **Enter a key…** to paste a key. **More agents…**
lists other available ACP Registry agents. The Harness checks the connection to an agent
or asks a model for one word. Use `/model` to change the model later and `/effort` to adjust
its reasoning effort. Setup may also ask about daily limits and starting at login.
`the-harness setup` repeats setup and `the-harness model` changes the model only.

Then the conversation opens. The task below is on a web page, which the agent reads as
text and looks at when it needs to; a model that reads images can do both.

## 2. Give it a task

Type:

```text
Go to python.org and find the newest stable Python release. Tell me its version
and the date it was released.
```

The command above selects the background browser. On first use, The Harness may need
to install the `browser` package and its environment.

The conversation fills in as it works. Each line starts with the part of the agent it
comes from: `model` for the model's words and the programs it writes, `e0` for those
programs as they run, `env` for the browser. Press **ctrl+t** to show the timeline above
it: a row for the model and a row for its programs. The model's row has a block for each
call and is empty between calls; when both rows have blocks at once, the model is
thinking about the next step while a program runs.

## 3. Add a message while it works

Before it answers, type:

```text
Also give me the link to the release notes.
```

Your message reaches the model at once. A program that is running goes on, and the
agent takes your message into account in its next step. To stop it instead, press
**Esc**: the turn stops, what it did so far stands, and your next message goes on from
there. To change the task, just say so.
[Interrupt and take over](/docs/use/interrupt/) has the details.

When it is done, it answers. The answer ends its turn, not the conversation: it waits for
your next message and keeps what it has. Type another task, or press **Ctrl+C** twice to
leave; the conversation stays in the session host until you end it with `/end`.
To return to a running session, find its ID with `the-harness sessions ls` and run
`the-harness sessions attach ID`.

## 4. One task, from a script

```bash
the-harness run "What is the newest stable Python release? Answer with its version only." -p --workspace browser
```

`the-harness run` does one task and ends; a script names where it works with `--workspace`
(nobody is there to ask); `-p` prints only the answer, and `--json` prints
every event as a JSON line. [Run from the CLI](/docs/use/cli/) has more.

## 5. Replay the run

Use `the-harness replay RUN` for terminal records or add `--json` for original events.

## Next

- [Use the terminal](/docs/use/terminal/): keys, sessions and sub-agents in the terminal.
- [Let it learn an environment](/docs/learn/learn-an-environment/): have the agent learn
  an app or a game before it works in it.
- [Permissions and privacy](/docs/configure/permissions/): before you let the agent use
  your own desktop.
