---
title: "Quickstart"
description: "From install to a finished task on your own computer: connect a model, give a task, add a message while it works, and replay it."
---

This page takes you from a fresh install to a finished task. The agent works in a
background browser of its own and never touches your mouse, keyboard or windows. You need Python 3.11 or newer, Google Chrome, and one of these: a key for a model provider, a
model on this computer, or an agent signed in here (Claude Code, Codex, Gemini CLI, Grok and others). [Models and providers](/docs/configure/models/) lists them all.

## 1. Install and connect a model

```bash
npm install -g @lmmslab/harness   # or: pip install the-harness
the-harness
```

The first run looks at what is on this computer and lists it:

```text
The Harness

Model source
> 1. Claude Code       signed in
  2. Grok              can be installed
  3. OpenRouter        key · OPENROUTER_API_KEY
  4. Codex             not installed
  5. Antigravity CLI   not installed
  6. More agents…
  7. Enter a key…
  ↑ ↓ to move · Enter to choose · Esc to leave
```

Press Enter on one that was found, choose **More agents…** for any other agent of the ACP
Registry (Gemini CLI is one), or choose **Enter a key…** and paste a key. An agent marked
*can be installed* (Grok, and those under More agents) is installed when you choose it, and
when it is not signed in yet you sign in to it right there, through the ways it offers
(Sign in with Grok): no command line of it has to be installed first. One marked
*not installed* goes through its own command line, which has to be on this computer. The Harness asks the source for one word, keeps it only when it answers, and says
what went wrong when it does not. An agent then asks which of its models to use (Enter keeps the one it is set to);
`/model` changes the model later and `/effort` how hard it thinks. A key that works is kept in `~/.harness/config.toml`,
also when it was found in your shell's environment, so that the agent can use it when it
starts with the computer. Everything else keeps its default; `the-harness setup` runs this
again and `the-harness model` changes the model only.

Then the conversation with your agent opens. Leave it with `/exit`: the task below is a
**session**, a conversation made for one task, which works in a background browser.

## 2. Give it a task

```bash
the-harness --workspace browser
```

The task is on a web page, which the agent reads as text and looks at when it needs to; a
model that reads images can do both. Type:

```text
Go to python.org and find the newest stable Python release. Tell me its version
and the date it was released.
```

`--workspace` names where the session works: `none` (conversation only), `project` (a
folder, with `--folder`), `browser` (a background browser), `apps` (your applications in the
background), `desktop` or `display` (a separate display). The first time, The Harness
installs the `browser` package and its environment, which takes a moment; later tasks start
at once.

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
leave; the session stays in the session host until you end it with `/end`, and
`the-harness sessions attach ID` comes back to it later (`the-harness sessions ls` lists the ids).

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
