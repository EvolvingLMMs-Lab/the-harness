---
title: "Use the Python API"
description: "Start and steer sessions, read their traces as they are written, manage packages, and run an episode in your own process."
---

Everything the app and the CLI do is available from Python. There are three entry
points:

| Module | For |
|---|---|
| `harness.host` | sessions of the session host, shared with every other frontend |
| `harness.packages` | installing and listing packages |
| `harness.sdk` | the interface packages build on: skills, `ClosedLoop`, events, workers |

## Sessions

This driver sends one follow-up after a successful turn (`answer` for the built-in agent or `end_turn` for an external ACP agent). It waits for `IDLE` before sending. If the turn fails, is cancelled or needs user input, the driver shows the reason and exits.

```python
from harness.host import Host

host = Host.connect()
conversation = host.task("What is 6 times 7?", workspace="none")
follow_up = "Double that number."
answered = False
try:
    for r in conversation.records():
        event = r["event"]
        if event == "agent_message":
            print("agent:", r["text"])
        elif event in ("turn_result", "external_turn_end"):
            reason = r.get("reason") or r.get("stop_reason")
            if reason not in ("answer", "end_turn"):
                raise SystemExit(reason)
            answered = True
        elif event == "error" or (event == "state" and r["status"] not in ("RUNNING", "IDLE")):
            raise SystemExit(r.get("message") or r.get("reason") or r["status"])
        elif event == "state" and r["status"] == "IDLE" and answered:
            if not follow_up:
                break
            conversation.send_message(follow_up)
            follow_up, answered = None, False
finally:
    conversation.close()
```

For an experiment, choose a workspace that runs its bench. `host.start` takes `experiment`, `task`, `seed`,
`model`, `workspace`, `instruction`, `confirmation` (ask before each program), `sets`
(`--set` items) and `title`. It returns a conversation with:

| Method | |
|---|---|
| `send_message(text)` | send a message between turns to start the next one. An external ACP agent rejects messages during a turn |
| `pause()`, `resume()` | stop at the next step, go on. An external ACP agent cancels the turn on pause and needs a new message to continue |
| `cancel()` | end the turn that runs; the conversation waits for the next message |
| `confirm(accept, reason="", remember=None, *, request_id=None)` | answer a pending request. Sensitive steps and external ACP requests require the waiting record’s `request.id`. For the built-in agent’s mouse and keyboard input, `remember` takes `once`, `app`, `session` or `always` |
| `close()` | end the conversation |
| `records()` | the trace's records, old ones first, then new ones as they come |
| `describe()` | its session: status, what it waits for, its agents |
| `memory()` | what it remembers: this run's entries (what it saw and where) and its library's, in one format |

The host lists and steers every session, whichever frontend started it:

```python
for session in host.sessions():
    print(session.id, session.status, [agent["id"] for agent in session.agents()])

host.approve("3f9a")                          # what an agent of the session waits for
host.stop_session("3f9a")
host.conversation("3f9a/a1").send_message("Use the other account.")   # one of its agents
```

Each record is a dictionary with `seq`, `time`, `event` and the fields of its kind;
[Events and traces](/docs/reference/traces/) lists them all.

## Packages

```python
from harness import packages

packages.install(["workspace"])          # and what it depends on
packages.installed()                     # [{name, version, source, provides, ...}]
packages.search("robot")
packages.info("browser")
packages.update()
packages.remove(["workspace"])
```

The same as `the-harness install`, `the-harness list` and the other package commands
([Packages](/docs/configure/packages/)).

## An episode in your own process

To embed the agent in a program of your own, without the session host, run a
conversation in your process:

```python
from pathlib import Path

from harness.runtime.task.run import TaskRun
from harness_eval.run import load_task_config

config = load_task_config("my-experiment.toml", task="play", seeds=[0])
conversation = TaskRun(config, 0, Path("runs/mine/seed-0"), interactive=True)
conversation.trace.subscribe(print)      # every record as it is written
conversation.start()                     # the episode runs on a thread of its own
conversation.send_message("Collect the coins first.")
conversation.close()
```

The episode ends with your process.

## Agent identities and what is connected

`harness.sdk.Agent` is an agent identity: its chats (say, queue, stop, compact), its
calendar, usage, settings, channels and skill sources, one to one with the commands
([Agent identities](/docs/use/identities/#in-python)). `harness.sdk.connectors` manages what
is connected for every identity: MCP servers (`mcp_servers`, `mcp_add`, `mcp_remove`,
`mcp_enable`, `mcp_test`) and external agents (`agents`, `agent_add`, `agent_remove`,
`agent_test`); `harness.sdk.Settings(harness.sdk.data())` reads and changes the settings.

```python
from harness.sdk import Agent, Settings, connectors, data

print(Agent().say("What is on my calendar today?")["answer"])
connectors.mcp_add("files", command="npx", args=["-y", "@example/files-server", "/data"])
Settings(data()).update({"approvals": {"ask": "programs"}})
```

A failure is a `harness.sdk.Problem`: `reason`, `fix` (what to do about it) and `code`.

## For packages: harness.sdk

Code inside a package imports The Harness only through `harness.sdk`: the session and
skill conventions, `ClosedLoop`, events and traces, embodiments and benches, service
clients, settings and paths. It changes incompatibly only with a new major version.
[Write a skill](/docs/extend/skills/) and [Write a package](/docs/extend/packages/) show
it in use, and the [Python API reference](/docs/reference/api/) documents every module.
