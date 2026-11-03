# app

The app: talk with the agent in a window of your browser, watch the screen it works on and the timeline of what worked when, and change your settings.

## Install

```bash
harness app
```

`harness app` installs the package the first time and opens the app. Nothing outside Python is needed: the app is a local web page, served on this computer only.

## Use

The app shows the same conversations as `harness` in the terminal, from the same session host: start one in either and follow it in the other.

- **The conversation**: your messages, the agent's words, and a card for each thing it does, which opens to its steps in plain words and its code.
- **On the right**: the screen the agent works on, live; its plan with the steps checked off; the tools it used; the timeline.
- **The workspace**: before a conversation's first message, choose where it works: this desktop, a background browser, apps in the background, or a display of its own.
- **Controls**: **Stop** (or Esc) pauses it at its next step, **Continue** goes on, **Take over** gives you the computer until **Hand back**. A message reaches the agent at once.
- **The timeline over the screen**: **⧉** floats it in a small window on top, which lets the mouse through and never takes the focus.
- **Several conversations**: the list on the left, each with its sub-agents under it; **⋯** renames, pins, exports (`.zip` or video) or deletes one.
- **The developer view**: `/dev` on the app's address shows every trace record, program and span of a conversation.

The guide is [Use the app](https://harness.lmms-lab.com/docs/use/app/).

## Settings

**Settings** changes `~/.harness/config.toml`, the same file the terminal reads: the model and its key, permissions and limits, packages (installed packages, their skills, adding more, and whether a task may install what it needs), connectors (MCP servers and Agent Skills), the computer's workspaces, the mouse and keyboard, what the agent should know about you, what it learned, and your data. The [settings reference](https://harness.lmms-lab.com/docs/reference/settings/) lists every key.

## Options

```bash
harness app --port 9000 --no-browser
```

The app listens at `http://127.0.0.1:8780/` with a session key in the address, and prints the address it opened. The page is served by the session host, so `harness app` returns at once and conversations go on after the terminal closes. `--in-process` serves it from the command's own process instead, until Ctrl-C.

## Limits

- The app is reachable from this computer only. To use it from another computer, forward the port over SSH and open the printed address there.
- Every screenshot goes to the model provider with its request: close what a task does not need, or use a background browser or a display of its own.
