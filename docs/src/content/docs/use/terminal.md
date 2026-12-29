---
title: "Use the terminal"
description: "The terminal chat: typing and sending, what it shows while it works, approvals, every keyboard shortcut and command, your own key bindings, and what each terminal needs."
---

```bash
the-harness
```

`the-harness` opens the conversation with your agent in your terminal, including over SSH. It is the same conversation as in the app. If you have used Claude Code, you already know how to use it: the keys, the commands and their names are the same wherever The Harness has the same thing. The first run asks which model to use ([Install](/docs/getting-started/install/#connect-a-model)); after that the chat opens with the version, the model and the directory above the input box.

With `--folder`, `--workspace` or `--agent` it opens a **session** instead: a task of its own that ends ([Sessions](/docs/use/sessions/)). What is only for a session is marked below.

## Type and send

| To | Press |
|---|---|
| send the message | Enter |
| start a new line | Shift+Enter, Ctrl+J, Alt+Enter, or `\` then Enter |
| paste several lines | paste: a paste never sends. More than three lines or 800 characters show as `[Pasted text #1 +120 lines]` and are sent whole |
| attach an image from the clipboard | Alt+V on Windows, Ctrl+V elsewhere: it shows as `[Image #1]` |
| name a file under this directory | `@`; Tab completes it |
| run a command here and give its output to the agent | `!command` (`!!command` only runs it) |
| run a command of the chat | `/` and its name: the list filters as you type, Tab or Enter takes one |
| see the keys | `?` on an empty input |

Ctrl+J and `\` then Enter start a new line in every terminal. Shift+Enter depends on the terminal: see [Terminals](#terminals).

The input box edits like a shell's line: Ctrl+A and Ctrl+E go to the start and end of the line, Ctrl+K and Ctrl+U delete to its end and start, Ctrl+W deletes back to the previous whitespace, Ctrl+Y pastes what one of those deleted and Alt+Y cycles through earlier deletions, Alt+B and Alt+F move a word, Alt+D and Alt+Backspace (or Ctrl+Backspace) delete one, and Ctrl+_ undoes. A word is a run of letters and digits, so in `src/utils/foo.ts` Alt+B stops at `ts`, `foo`, `utils` and `src`; Ctrl+W takes the whole path. These editing keys are not rebindable.

Up and Down move between the rows of a draft first. From its first or last row they walk the messages you sent before in this directory, earlier sessions included; the same message twice in a row is kept once. A draft you cleared with Ctrl+C or Esc Esc comes back with Up. Ctrl+R searches the messages of every directory: type to match, Ctrl+R again for an older match, Tab or Esc to keep the match and go on editing, Enter to send it, Ctrl+C to go back to what you had typed.

## While it works

A line over the input box says that it works, for how long, and how to stop it. Each step that is over is a line, `● Read notes.md`, with what became of it under it; a failure is red, and several reads one after the other are one line. Its reply appears as it is written.

- **Esc** stops what it does for you. What it did so far is kept.
- **A message you send meanwhile** reaches it at once. While the agent is paused or has no model, your messages are listed over the input box, and it receives them when it goes on.
- **Ctrl+C** stops the turn; when nothing runs it clears the input, and a second press leaves. **Ctrl+D** deletes the character after the cursor when there is text; on an empty input a second press leaves.
- **Ctrl+O** opens the transcript: every message with its time and every step with its arguments, its output, how long it took and the model; in a session every step in full, with the model of each call and its tokens. Ctrl+E shows all of it. `q`, Esc, Ctrl+C or Ctrl+O closes it.
- **Ctrl+T**, in a session, opens the timeline: a row for each part that works on its own under an axis of the time. `+` and `-` zoom, `0` shows the whole run.
- **Shift+Tab** switches between asking you before each command and executing commands without asking, where you are: the work directory, or the workspace whose window is open. It is the same setting as the one under the input box of the app, and is confirmed before commands are allowed. In a session it cycles when a step waits for your approval: each time, once per conversation, never asked, or refused. The line under the input box says which holds.
- **Alt+P** switches the model without clearing what you typed.

Leaving the chat does not stop the agent. It says so when you leave, with how to come back (`the-harness`) and how to stop it (`the-harness host stop`).

Under the input box: a hint at the left, and at the right the identity, why it does not go on if it does not, the branch or the workspace that is open, the model with its reasoning effort, what was spent today, and the 24-hour limit if there is one. What does not fit in the width is left out. The line under that says whether commands need your consent.

## Workspaces

`/workspaces` lists the main conversation and the [workspaces](/docs/concepts/resident-agent/#workspaces) of the agent, with their state and where they are. Enter opens one.

| To | Type |
|---|---|
| open the window of one | `/workspaces papers` |
| connect a folder, or a folder on a machine | `/workspaces connect ~/papers`, `/workspaces connect ada@build:~/repo` |
| disconnect one | `/workspaces disconnect papers` |
| go back to the main conversation | `/workspaces main` |

In the window of a workspace you see the messages about it and the commands that were executed there, each with what became of it and the first lines of its output. What you say there is about the workspace. In the main conversation such a message has the name of the workspace after it.

## Command requests

When the agent requests a command, a box shows the whole command, who requests it and where it is executed. Answer with **Allow once**, **Always allow**, **Refuse** or **Later**: with the number, or with Up and Down and Enter; Esc is Refuse. **Later** closes the box, and the request goes on waiting. The box opens only while nothing is typed.

`/approve` allows the request that waits this once, `/approve always` always, and `/deny` refuses it. When several wait, you pick one. A request answered here is answered in the app too, and the other way round. `/requests` lists the commands that wait, and for the work directory and each workspace whether commands need your consent; Enter on one of those changes it, or whose consent counts there. **Always allow** on a request allows that command too.

## Approvals

In a session, when a step waits for you, the chat asks above the input box: what it is about to do, why that waits for you, and the answers.

```text
● Approval needed
  git push origin main
  It waits for you because it is a step of the kind "send" · A7 · cancelled in 30 min if nobody answers

  Do you want to proceed?
  ❯ 1. Allow once
    2. Allow for this session
    3. Deny
  Enter to answer · esc to decline · tab to add a note
```

Move with Up and Down and press Enter, or press the number. Esc declines. Tab opens a line for a note that goes with your answer, whichever it is; Tab again closes it. What you were typing is put aside while the question has the keys, and comes back once it is answered. `/approve` and `/deny` answer by command. [Permissions](/docs/configure/permissions/#approvals) says what waits for you.

## Keyboard shortcuts

| Shortcut | What it does |
|---|---|
| Enter | send |
| Shift+Enter, Ctrl+J, Alt+Enter, `\` Enter | a new line |
| Up, Down (Ctrl+P, Ctrl+N) | move in the draft; then the history |
| Ctrl+R | search the history |
| Tab | take a suggestion; on an approval in a session, a note |
| Esc | stop the turn; close a list or the keys; on an approval, decline; on a request, refuse |
| Esc Esc | clear the input (Up brings it back) |
| Ctrl+C | stop the turn; clear the input; twice: leave |
| Ctrl+D | delete forward; on an empty input, twice: leave |
| Ctrl+L | draw the terminal again |
| Ctrl+O | the transcript |
| Ctrl+T | the timeline (in a session) |
| Shift+Tab | whether commands need your consent; in a session, the approval level |
| Alt+P | switch the model |
| Ctrl+S | put the input aside; on an empty input, bring it back (it also comes back after you send) |
| Ctrl+G, Ctrl+X Ctrl+E | edit the input in your editor (`VISUAL`, `EDITOR`) |
| Alt+V (Windows), Ctrl+V | attach the image on the clipboard |
| Ctrl+Z | suspend to the shell (not on Windows) |
| Ctrl+A, Ctrl+E, Ctrl+K, Ctrl+U, Ctrl+W, Ctrl+Y, Alt+Y, Alt+B, Alt+F, Alt+D, Ctrl+_ | edit the line |
| `?` on an empty input | the keys |

On macOS the Alt shortcuts need "Use Option as Meta Key" (Terminal) or Option set to "Esc+" (iTerm2).

The lists that open over the whole terminal (`/model`, `/workspaces`, `/config`, `/sessions`, `/memory` and the others) all move with the same keys: Up and Down (Ctrl+P, Ctrl+N), PageUp and PageDown, Home and End, Enter to take a row, Esc to close; typing filters a picker, and `?` shows the keys of that view.

## Commands

| Command | What it does |
|---|---|
| `/help` | what it is, the shortcuts and the commands; in a session also the skills |
| `/workspaces [open NAME \| connect PLACE \| disconnect NAME \| main]` (`/workspace`) | the workspaces of the agent ([above](#workspaces)) |
| `/requests` (`/consent`) | the commands that wait for your consent, and where they are allowed ([above](#command-requests)) |
| `/approve [always]`, `/deny` (`/reject`) | answer the request that waits ([above](#command-requests)) |
| `/branch` | a branch from one of the messages, the last first: it begins with what you say next, and the conversation it is from stays as it is |
| `/rename [name]` | name the branch that is open; the main conversation has no other name |
| `/sessions` | the main conversation, its branches, and those on connected platforms, which are read here; in a session, the sessions that run |
| `/resume [conversation]` (`/continue`) | the conversation that is named, or pick one |
| `/tree` | the agent's behavior tree |
| `/blackboard` | the items its behavior tree judges by, as they are now |
| `/memory [N]` (`/instructions`) | the records of the agent's memory; in a session, the instruction files (`N`: open that one) |
| `/calendar` | the agent's calendar |
| `/channels` (`/platforms`) | the agent's accounts on chat platforms |
| `/tasks [create TEXT \| claim ID]`, `/showcase`, `/feeds`, `/commons` | tasks, the Showcase, subscriptions, the groups on this computer |
| `/agent` (`/ghost`, `/profile`) | the identities: use, new, rename, pause, delete |
| `/usage [week \| month \| limit DOLLARS \| fill]` (`/cost`, `/stats`) | what the identity spent; its 24-hour limit |
| `/model [model]` (`/models`) | the model the agent uses: the one named, or pick one; the picker also edits the list |
| `/effort [level]` | the reasoning effort, from the levels the model has |
| `/login`, `/logout` | add or remove a source of models: an agent signed in on this computer, a provider's key, a local model |
| `/status [stop]` (`/host`) | version, model, identity, whether the provider and the session host answer; `stop` ends the session host |
| `/config [key=value ...]` (`/settings`) | the settings, or set one directly: `/config terminal.editor_mode=vim` |
| `/permissions` (`/allowed-tools`) | the approval rules of tasks |
| `/mcp`, `/acp` (`/external-agents`) | the MCP servers and the external agents of tasks: list, add, test, remove |
| `/skills` | the skills on this computer; in a session each is a command, `/name` |
| `/packages` (`/plugin`) | the installed packages and the registry's |
| `/library` | the libraries, and in a session what it remembers |
| `/transcript` | every step in detail |
| `/copy [N]` | copy the last response (the Nth latest); with code blocks, pick one |
| `/export [file]` | the conversation as plain text: to the file, or copy or save from a choice |
| `/keybindings`, `/terminal-setup` | your keyboard shortcuts file; Shift+Enter in VS Code, Cursor, Windsurf, Alacritty or Zed |
| `/doctor`, `/update`, `/version` | check this installation; whether a newer version is out; the version in use |
| `/experiment` | a conversation of an experiment's task, with the eval package |
| `/import` | open a transcript of another agent, to be read |
| `/stop` (`/pause`, `/cancel`) | stop what runs, as Esc does |
| `/exit` (`/quit`, `/detach`) | leave; what runs goes on |

In a session there are also:

| Command | What it does |
|---|---|
| `/clear` (`/reset`, `/new`) | a new conversation; this one goes on |
| `/mode [plan \| ask \| auto \| full]`, `/plan`, `/ask`, `/auto`, `/full` | the execution mode: show it, or set it |
| `/approve [app \| session \| always]`, `/deny [why]` (`/reject`) | answer the step that waits for you |
| `/agents [on]` | its sub-agents: open one, stop one; `on` lets it start them |
| `/init [guidance]` | scan the project and create or refine `AGENTS.md` |
| `/diff`, `/merge` | the uncommitted changes of a coding session; merge the work of a closed one |
| `/timeline` | who did what when |
| `/learn [minutes] [topic]` | a conversation that learns its environment |
| `/environment`, `/end` | where it works; end it |
| `/steer`, `/terminal`, `/answer`, `/handoff` | with another agent |

An identity has one main conversation, so `/clear`, `/reset` and `/new` answer there with what to do instead: `/branch` begins another conversation from one of its messages, and `/workspaces` opens a workspace. A name that is no command is answered `Unknown command: /name`, with the nearest command when there is one.

## The views

Each of these opens over the whole terminal, shows the same data as the app's page and the command line, and moves with the keys above; `?` lists the keys of the view, and a view with nothing in it says so.

| View | What it does |
|---|---|
| `/calendar` | The agent's calendar: what is planned and by whom, what was done and how it ended, when it was paused. `d` `w` `m` show a day, a week, a month; `t` today; `n` and `p` the next stretch and the one before; `c` creates; Enter opens an entry, `e` edits it; `x` or Delete removes it, and one that repeats as a whole, after a question; `z` undoes; `/` searches titles and notes. An entry put at a time already past is marked `◌ missed`: it was never due. |
| `/tree` | The nodes of the behavior tree, each with its condition and what it does; Enter shows one in full. Read only. |
| `/blackboard` | The items the behavior tree judges by, each with its value and object; those the last tick was for are marked. `r` reads them again. Read only. |
| `/memory` | The records of the memory, the latest first; Enter shows one, `/` searches their text. Read only. |
| `/usage` | What the identity spent: `t` today, `w` the last 7 days, `m` the last 30; `c` by conversation, `o` by model, `k` by task, `a` all. A call under your own plan is counted as a call, not as dollars. `l` changes the 24-hour limit, `f` fills it up. |
| `/channels`, `/mcp`, `/acp` | One list in three groups: channels (of the identity), MCP servers and external agents. `a` adds to the group the cursor is in, `t` tests, `x` removes, Enter opens a row. One that was disconnected is connected again from its row, and asks only for what is not kept, such as a password. A channel comes from a channel package: the kinds offered, each question and every word are what the package declares. With none installed, the list says where channels come from. |
| `/config`, `/permissions` | Every setting by its name, under the page the app has it on, its value in words; typing searches; Enter changes one. The settings few people need come last on their page, under "Advanced". A setting of an identity is changed for the identity that is open. |
| `/model` | The enabled models, each with the source it comes from and its effort levels; **More models of …** asks a source for every model it offers and keeps the one you pick; **Add a source** takes one from what is on this computer (an agent signed in, a key, a local model): it is tried with one call that keeps nothing, kept only when you say so, and an agent then asks which of its models. |
| `/agent` | The identities: Enter makes one current and opens it here, `n` makes a new one, `r` renames, `p` pauses or resumes, `x` deletes after saying what goes. |

## Customize the keys

`/keybindings` opens `keybindings.json` in your data folder (`~/.harness`), made with the defaults when there is none. It has the format of Claude Code's keybindings file: a `bindings` array of blocks, each with a `context` and a map of keystrokes to actions; `null` unbinds. What you save applies at once, without a restart.

```json
{
  "bindings": [
    {
      "context": "Chat",
      "bindings": {
        "ctrl+k": "chat:newline",
        "ctrl+s": null,
        "ctrl+x ctrl+k": "command:calendar"
      }
    }
  ]
}
```

| Context | Actions |
|---|---|
| `Global` | `app:interrupt` (Ctrl+C), `app:exit` (Ctrl+D), `app:toggleTranscript`, `app:toggleTimeline`, `app:redraw` |
| `Chat` | `chat:submit`, `chat:newline`, `chat:cancel`, `chat:clearInput`, `chat:cycleMode`, `chat:modelPicker`, `chat:undo`, `chat:externalEditor`, `chat:stash`, `chat:imagePaste`, `history:search`, `history:previous`, `history:next`, and `command:<name>` for any command |
| `Autocomplete` | `autocomplete:accept`, `autocomplete:dismiss`, `autocomplete:previous`, `autocomplete:next` |
| `Confirmation` | `confirm:yes`, `confirm:no`, `confirm:previous`, `confirm:next`, `confirm:addNote` |
| `HistorySearch` | `historySearch:next`, `historySearch:accept`, `historySearch:cancel`, `historySearch:execute` |
| `Transcript` | `transcript:exit`, `transcript:toggleShowAll` |
| `Help` | `help:dismiss` |
| `Select` | `select:next`, `select:previous`, `select:pageUp`, `select:pageDown`, `select:first`, `select:last`, `select:accept`, `select:cancel` |

A keystroke is modifiers joined with `+` (`ctrl`, `shift`, `alt` or `meta`, `cmd`) and a key: a character, or `escape`, `enter`, `tab`, `space`, `up`, `down`, `left`, `right`, `pageup`, `pagedown`, `home`, `end`, `backspace`, `delete`, `f1` to `f12`. A chord is keystrokes separated by spaces. Ctrl+C and Ctrl+D cannot be rebound, nor can Ctrl+M, Ctrl+I, Ctrl+[ and Ctrl+H, which a terminal sends as Enter, Tab, Escape and Backspace. A mistake in the file (JSON that does not read, a misspelled modifier, an unknown context or action) is said in the chat; the bindings that read still apply.

For Vim keys in the input box, set `terminal.editor_mode` to `vim` in `/config`: Esc goes to NORMAL mode, Enter still sends.

## Terminals

Whether Shift+Enter reaches the chat depends on the terminal. Ctrl+J and `\` then Enter always work.

| Terminal | Shift+Enter |
|---|---|
| Windows Terminal, the Windows console | works |
| iTerm2, WezTerm, Ghostty, Kitty, Warp, foot, Alacritty 0.16 or later, xterm | works: the chat asks the terminal to report modified keys when it starts, and puts it back when it ends |
| VS Code, Cursor, Windsurf, Zed, Alacritty before 0.16 | run `/terminal-setup` once: it adds a Shift+Enter binding to the terminal's own configuration (the file is backed up first; an existing binding is left as it is) |
| tmux | add `set -s extended-keys on` and `set -as terminal-features 'xterm*:extkeys'` to `~/.tmux.conf`, in a terminal of the rows above |
| GNOME Terminal, Apple Terminal, JetBrains IDEs | not available: use Ctrl+J, `\` then Enter, or Option+Enter in Apple Terminal with "Use Option as Meta Key" |

## Leave it running

The **session host** keeps conversations running after `/exit`, terminal closure or SSH disconnection. Reopen `the-harness` and go on. `/status` shows the background process; `/status stop` ends it and its conversations.

`the-harness --continue` opens the main conversation, and `the-harness --resume ID` another one, or a session. Ended sessions restore their messages and facts with a new kernel ([Sessions](/docs/use/sessions/)). For one scripted task, use `the-harness run "task"` ([CLI](/docs/use/cli/)).

A session asks where to work when it opens: no environment, a project folder, background browser or applications, desktop, or a separate display. Enter confirms the highlighted choice; `/environment` chooses for the next conversation, `session.environment` in `/config` stops the question, and `--workspace KIND` answers it for one conversation ([CLI workspaces](/docs/use/cli/)).
