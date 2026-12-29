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

```python
from harness.host import Host

host = Host.connect()                        # starts the session host when it does not run
conversation = host.task(
    "Find the opening hours of the city library.",
    workspace="browser",                     # where it works, as --workspace of the-harness run
)

for record in conversation.records():        # the trace's records, as they are written
    if record["event"] == "agent_message":
        print("agent:", record["text"])
    if record["event"] == "turn_result":     # the turn is over: an answer, a limit or an error
        break

conversation.send_message("And on Sundays?")   # the same conversation goes on
conversation.close()
```

`host.task(text)` starts a conversation of the agent with that first message, as
`the-harness run` does. It takes `workspace` (`none`, or a kind the installed packages
give), `folder`, `confirmation` (ask before each program), `files`, `agent`,
`model_entry` and `reasoning_effort`. `host.start` starts a conversation of an experiment
instead and takes `experiment`, `task`, `seed`, `model`, `workspace` (one the experiment's
bench runs in), `instruction`, `confirmation`, `sets` (`--set` items) and `title`. Both
return a conversation with:

| Method | |
|---|---|
| `send_message(text)` | a message for the agent, which gets it at once; after a turn it starts the next one |
| `pause()`, `resume()` | stop at the next step, go on |
| `cancel()` | end the turn that runs; the conversation waits for the next message |
| `confirm(accept, reason="", remember=None)` | answer what it waits for: a program, or the mouse and keyboard (`remember`: `once`, `app`, `session`, `always`) |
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

`harness.sdk.Agent` is an agent identity: its conversation (say, stop, chat), its behavior tree and memory, its
calendar, usage, settings and channels, one to one with the commands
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
