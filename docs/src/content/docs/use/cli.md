---
title: "Run from the CLI"
description: "The harness command: a first message, print mode, status, doctor, config, sessions and logs; one task with the-harness run; conversations driven by another program with the-harness run rpc."
---

`harness` is for talking with the agent, and the same command looks after it: what it is
connected to, its settings, its chats, its logs. To use the task engine from a script or
another program, `the-harness run` and `the-harness run rpc` work without a conversation on screen.

## The everyday commands

```bash
harness                              # the chat
the-harness "explain this folder"        # the chat, started with that message
the-harness -p "what changed today?"     # answer and exit
git diff | the-harness -p "review this"  # what is piped in goes with the question
the-harness -c                           # go on with the most recent chat
the-harness -r "trip notes"              # go on with a chat, by its id or title; -r alone lists them
```

A word that is no command is the chat's first message. One word that is close to a command
is taken for a slip: `harness udpate` prints `Did you mean harness update?` and ends with
status 2, starting nothing. `the-harness --help` lists the commands on one screen, and
`the-harness COMMAND --help` describes one.

`-p` (`--print`) answers without the chat on screen: the agent identity takes the question
in a chat of its own (`-c`: in its most recent chat, `-r CHAT`: in that one), and the
command ends when its turn is over, with status 0 when it answered. `--output-format` is
`text` (the answer), `json` (one object: `result`, `is_error`, `session_id`, `identity`) or
`stream-json` (every record of the turn as a line, then that object). `--model ENTRY` uses
another model of the model list for that chat. Ctrl+C stops the turn.

| Command | |
|---|---|
| `the-harness status` | version, model, identity, session host and what is connected, on one screen (`--json`) |
| `the-harness doctor` | what is missing on this computer, each line with its fix: Python, the model and its key or sign-in, whether the session host starts, packages that were left out, which `harness` this terminal runs. Exit status 0 when nothing is missing, 1 otherwise (`--json`) |
| `the-harness setup`, `the-harness model` | the first run again; the model only |
| `the-harness config show \| get KEY \| set KEY VALUE \| unset KEY \| edit \| path` | the settings, each named `section.key` ([Settings](/docs/reference/settings/)); `--identity ID` reads and writes an agent identity's own value; a provider's key is set by its variable's name (`the-harness config set OPENROUTER_API_KEY ...`) and kept with the credentials |
| `the-harness sessions` | the identity's chats: `list` (`-q TEXT`, `--archived`), `new`, `rename CHAT TITLE`, `pin`, `archive`, `delete`; and the sessions of tasks (`ls`, `show`, `stop`, `resume`, ...) |
| `the-harness logs [NAME] [-n N] [-f]` | the last lines of a log (default: the session host's); `the-harness logs list` shows the logs there are |
| `the-harness host [status \| start \| stop \| restart \| install \| uninstall]` | the session host: how it runs, start or stop it, start it at login |
| `the-harness usage`, `the-harness calendar`, `the-harness agent`, `the-harness library` | an identity's spending, calendar, the identities themselves and what one learned ([Identities](/docs/use/identities/), [Spending](/docs/use/spending/)) |
| `the-harness channels`, `the-harness mcp`, `the-harness agents`, `the-harness skills` | what it is connected to; each takes `list`, `add`, `remove` and `test`, and `mcp` also `browse`, `install`, `import`, `edit`, `tools`, `login` and `logout` ([Connect MCP servers and Agent Skills](/docs/extend/mcp/)) |
| `the-harness update` | update The Harness and the installed packages |
| `the-harness completion bash \| zsh \| fish` | print a completion script: `the-harness completion bash >> ~/.bashrc` |

Two commands of packages share a name with these: `the-harness config EXPERIMENT` is the
evaluation package's (an experiment's resolved configuration), and `the-harness status` with
service names or `--deploy` is the `local-models` package's (the services of a deploy).

Put options after their command: `the-harness run "task" --model MODEL`. A continuation, in either the terminal or `the-harness run`, keeps its saved model, workspace and run settings; omit new-conversation options such as `--model`, `--effort` and `--folder`. In an open terminal, `/effort LEVEL` changes that conversation; `/model` selects only new ones. Restarting an ended session requires its saved model entry to remain enabled. The terminal's `--agent` also rejects `--model` and `--effort`; an external agent task can use `the-harness run "task" --agent NAME --effort LEVEL`.

## One task: harness run

```bash
the-harness run "Rename the photos in ~/Pictures/trip by the date they were taken."
```

`the-harness run "task"` gives the agent the task, prints the conversation as it goes, and
ends with the agent's turn: once it has answered, or a limit or an error ended the turn.
Its exit status is 0 when it answered, 1 when it
ended in an error or without an answer, 2 on a usage error (including no model set up
and no terminal to ask in), and 130 on Ctrl-C.

| Option | |
|---|---|
| `-p`, `--print` | print only the agent's answer |
| `--json` | print every record of the run's trace as a JSON line, as it is written |
| `--continue`, `--session ID` | the task is one more turn of the session you last messaged or resumed, or of the one named, with its messages and facts ([Turns, and going on later](/docs/use/sessions/#turns-and-going-on-later)) |
| `--workspace none\|project\|browser\|desktop\|apps\|display` | where it works: `none` is conversation only (the model and your connected tools, nothing started); `project` works in `--folder`. Without it and without `--folder`, the setting `session.environment` decides: in a terminal it asks on stderr, with your last choice highlighted, also when the answer goes to a pipe (`answer=$(the-harness run "task" -p)`); without a terminal, or with `--json`, `ask` names this option and exits with status 2, and nothing is chosen for you |
| `--folder PATH` | the folder of a project task |
| `--space ADDRESS` | work in the space at this address (a `ws://` or `http://` URL of any space that speaks the Agent Space Protocol; `--workspace space`): the agent acts through its vocabulary ([Spaces](/docs/concepts/spaces/)) |
| `--agents` | sub-agents on for this conversation (they are off unless `session.agents` is `on`) |

```bash
answer=$(the-harness run "What is 6 times 7? Answer with the number only." --workspace none -p)
the-harness run "Explain why a leap year has 366 days." --workspace none --json > events.jsonl
```

Each JSON line is a trace record, with `seq`, `time`, `event` and the fields of its kind:
the model's requests and replies, each program and its result, each skill call, the
agent's messages, the state changes. [Events and traces](/docs/reference/traces/) lists
them all. The run is kept like any conversation, under `~/.harness/conversations/`, so
`the-harness replay RUN` can show it again.

When a step waits for you (a sensitive step, your mouse and keyboard, or every program
under `approvals.ask = "programs"`), `the-harness run` asks in the terminal, `Allow it?
[y/N]`; without a terminal it declines, with the reason, and the agent reads it.

The model must be set up first: run `the-harness` once in a terminal (or `the-harness setup`).

## A conversation from another program: harness run rpc

RPC starts a new conversation and rejects `--continue` and `--session`; use the single-task `the-harness run` form to continue an existing one. Background events do not change the implicit continuation target; scripts can select it explicitly with `--session ID`.

```bash
the-harness run rpc --workspace none
```

`the-harness run rpc` runs one conversation driven by JSON lines on its standard input, and
writes its records as JSON lines on its standard output. It ends when its input closes
or the conversation ends.

| In (one JSON object a line) | |
|---|---|
| `{"type": "prompt", "text": "...", "files": ["..."]}` | the first starts the conversation; later ones are messages to it (between turns, a message starts the next one); `files` (optional): paths it attaches |
| `{"type": "message", "text": "...", "files": ["..."]}` | a message for the agent. An external ACP agent rejects it while a turn is in progress |
| `{"type": "pause"}`, `{"type": "continue"}` | stop at the next step, go on. For an external ACP agent, `pause` cancels the turn. Send a new message once it stops |
| `{"type": "approve", "request_id": "..."}` | approve what it waits for; for your mouse and keyboard, `remember` (optional) keeps the answer: `once`, `app`, `session` or `always` |
| `{"type": "reject", "request_id": "...", "reason": "..."}` | reject it, saying why (optional) |
| `{"type": "confirm", "accept": true, "request_id": "..."}` | approve or reject, as above |
| `{"type": "end"}`, `{"type": "stop"}` | end the conversation |

These are the commands of the terminal chat (`/pause`, `/continue`, `/approve [app | session | always]`,
`/reject [why]`, `/end`), and do the same.

A sub-agent approval includes an `agent` and a `request_id`. Copy both fields into its `approve`, `reject` or `confirm` reply. For the main agent, copy `record.request.id` from the waiting state into `request_id`. Sensitive steps and external ACP approvals require an exact match. An ACP approval applies only once.

| Out | |
|---|---|
| `{"type": "started", "run": "..."}` | the conversation started |
| `{"type": "waiting", "agent": "a1", "what": "...", "request_id": "..."}` | a sub-agent waits for approval |
| `{"type": "record", "record": {...}}` | a record of its trace |
| `{"type": "error", "message": "..."}` | a line it could not take |

The built-in agent reports `turn_result` and an external ACP agent reports `external_turn_end`. This driver prints the stop reason and exits if it encounters an error or needs user input.

```python
import json
import subprocess

cmd = ["harness", "run", "rpc", "--workspace", "none"]
agent = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
try:
    prompt = {"type": "prompt", "text": "What is 6 times 7?"}
    print(json.dumps(prompt), file=agent.stdin, flush=True)
    for line in agent.stdout:
        msg = json.loads(line)
        if msg["type"] in ("error", "waiting"):
            raise SystemExit(msg.get("message") or msg.get("what"))
        r = msg.get("record", {})
        event = r.get("event")
        if event == "agent_message":
            print(r["text"])
        elif event in ("turn_result", "external_turn_end"):
            print(r.get("reason") or r.get("stop_reason"))
            break
        elif event == "error" or (event == "state" and r["status"] not in ("RUNNING", "IDLE")):
            raise SystemExit(r.get("message") or r.get("reason") or r["status"])
finally:
    agent.communicate()
```

To start and steer several sessions, or follow conversations the app and the terminal
started, use [the Python API](/docs/extend/python-api/).

## Benchmarks and sets of tasks

Running the agent over the tasks and seeds of a benchmark, resuming such a run and
scoring it come with the benchmark's package: install a compatible evaluation package, and its README on the [package directory](https://harness.lmms-lab.com/packages/)
describes its commands.
