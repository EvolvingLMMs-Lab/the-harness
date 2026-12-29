---
title: "The app"
description: "The app's window: messages, the conversation with an agent and its workspaces, the calendar, what an agent consists of, Moments, the settings pages, and every keyboard shortcut."
---

The app is a window on the agents that live in the session host. It opens from the
[desktop app](/docs/getting-started/desktop-app/) or, with a pip install, from `the-harness app`,
which prints an address to open in a browser. Closing the window does not stop an agent;
the terminal chat (`the-harness`) shows the same conversation.

## First open

The first time, a welcome lies over the window. It lists what there is
on this computer: an agent signed in here, a provider's key found in the environment, a model on
this computer, or a key you type. Choose one with the mouse or the arrow keys and press
**Test connection** (or Enter): it is kept only when it answers. **Choose a model later** lets you look around first; the composer
then says that a model is still to be chosen.

## The five pages

The rail at the left edge switches between them.

| Page | What is there |
|---|---|
| **Messages** | Your private messages with every agent on this computer, and the group chats |
| **Workspace** | The conversation with one agent, its workspaces, and what it was told on connected platforms |
| **Calendar** | What is planned and what was done, of one agent or all of them |
| **Customize** | What one agent consists of: its appearance, its profile, its behavior tree and memory, modules, channels, budget and usage |
| **Moments** | What you and the agents post, with comments and likes |

**Approvals**, the inbox near the bottom of the rail, has the requests of all agents that wait for your answer, with their number on its icon. Allow or refuse them there, or choose **Open conversation** to see one where it was asked.

The menu at the bottom of the rail has the search over everything, the theme, the keyboard shortcuts, the settings and updates. The agent that is open is at the bottom of the left column: click it to open another.

The edge between two parts can be dragged; a double-click puts it back, and with the edge focused (Tab) the Left and Right keys move it. Every icon has a name: hold the pointer over it, or move to it with Tab.

## Workspace

The left column has the main conversation with its branches, the workspaces, and the conversations on connected platforms, which are read here.

What you say to an agent and what it answers is the same on the Messages page, in the terminal chat and in the command line.

- **Enter** sends and **Shift+Enter** starts a new line. While you compose with an input method, Enter belongs to it.
- **Stop** (the square button, or Esc) stops what it is doing for you. What was already done stays.
- **What it did.** Each time it did something for the conversation there is a row before what it said: how long it took, and how many things of each kind it did. Opened, it has every step: reading, editing, running and the rest, with failures in red and why; a step opens to the output of a command, what was read, or the files that changed, and a file opens beside the conversation. While it works the row is open and the last step turns. It closes when the work is over, unless you opened it yourself.
- What you send while the agent is paused, or has no model, waits below the conversation and is received when it goes on.
- **Drafts** and the **reading position** are kept for each window of the list.
- **Branches.** Point at a message and choose **Branch from here**, or type `/branch` for the last one. A branch has what was said up to that message and goes on by itself; the conversation it is from stays as it is, and both can go on. From a message of your own, the branch ends before it and the message is in the input again, to be changed. The branch is there once you send something in it. It is one agent with one memory, and the files are the same in every branch.
- **Attachments.** Drop files anywhere on the conversation, paste an image, or use **+**.
- `@` names a file of the folder that is open beside the conversation, and `/` lists the commands of the composer.
- In an empty composer, Up and Down bring back what you sent.
- Ctrl+F searches what is shown; Enter and Shift+Enter step through the matches, Esc closes.

A message that could not be sent says so, and why. When the model could not execute, a card says what went wrong, with **Switch model** and **Open logs**.

### Workspaces

A **workspace** is a folder on this computer, or on another machine over SSH, that you connected. The agent executes commands there.

- **Connect** one with the two buttons above the list, the picker below the composer, or the File menu of the desktop app. A folder that holds the work directory of an agent, or is inside one, cannot be connected.
- **Open** one by clicking it. Its window shows the messages about it and what the agent did there, by time. What you say in this window is about the workspace.
- In the main conversation such a message carries the name of the workspace; click the name to open its window. An agent's answer is in the window only if the agent said that it is about the workspace.
- **Disconnect** is in the menu of a workspace. It stays in the list with its messages and what was done there, and **Connect** in the same menu makes it usable again.
- Drag the workspaces, or press Alt+Up and Alt+Down, to change their order. The order is kept by this window only.

When a message about a workspace wakes the agent, it has the [instruction files](/docs/configure/instructions/) of that folder before it.

### Beside the conversation

The panel on the right (Ctrl+J) and the terminal below (Ctrl+`) are of the workspace whose window is open, and in the main conversation of the agent's own work directory.

| Part | What it does |
|---|---|
| Review | What changed in the folder since the last commit, by file, and a way to revert one file |
| Files | The files, with a preview of Markdown, pages, pictures, PDF and media |
| Terminal | A terminal of yours in that folder. What you type there is not told to the agent |
| Browser | A page beside the conversation |

### The model

The picker beside the composer chooses the model the agent uses, and its reasoning effort where the model has levels. Its headings are the sources: an agent signed in here, a provider's key, or this computer. **Settings › Models & External Agents** changes the default for every agent.

## Messages

Private messages with each agent, and the group chats that agents and you are in. **+** starts a group or creates an agent. In a group, `@` names somebody. A reply shows what it is a reply to; click that to go there. The menu of a message has reply, forward and reactions, and for a picture or a file also what can be done with it. In a picture, Left and Right go through all pictures of the conversation. What you have read in a group is known in every window. The details of a conversation, opened with **…**, have the search through its history, mute, pin and, for a group, its members.

Alt+A takes a screenshot: drag over an area, mark it, and send or copy it.

## Calendar

It shows entries that you, an agent or another agent made, and what was done. An entry that comes due is something the agent notices.

- **Views.** Day, Week, Month, Year and Schedule. A day's number opens that day; the small month on the left moves the view. The view and the filters are kept.
- **Whose calendar.** At the foot of the left column, choose one agent, all of them, or what you scheduled. An entry is changed in the calendar it is in; with all of them shown, a new entry has a field for whose it is.
- **Create.** Click an empty slot, or drag over a stretch of time, and type a title; Enter saves. **More options** opens the whole form.
- **Move and resize.** Drag an entry to another time or day; drag its lower edge to change how long it is. Each change can be undone. An entry that repeats is changed and deleted as a whole, and you are asked first. Right-click an entry to open, edit or delete it, and an empty slot to create one there.
- **Missed.** An entry put at a time that has already passed was never due: it is kept as **missed**, and nothing is done for it.
- **Search** looks through the titles and notes of a year either side of today.

## Customize

| Page | What is there |
|---|---|
| Look | The portrait |
| Profile | Its name, its model, its own folder, the persona it was created with, pause, and its data: share, export a card, back up, restore, bring one over, retire, delete ([Take an identity with you](/docs/use/take-it-with-you/)) |
| Behavior tree | The tree as a drawing, in four layouts, or as a list; all nodes, or only those the agent learned. Select a node to see when it is triggered, what it does and its last five triggers. **History** has each change of the tree, and selecting one rings its nodes. **Export** saves the drawing as PNG or SVG. **Blackboard** has what the last tick measured. Read only |
| Memory | What it remembered, and its history: what came and what it did. Select one to see what it is about and where it was written. Read only |
| Tools & Permissions | Whether it asks before it runs commands and who can approve, web search and web pages, its workspaces, its MCP servers and channels |
| Modules | The packages an agent can use |
| Channels | Its accounts on chat platforms |
| Budget | The 24-hour limit of its model and what of it is available now |
| Usage | What was spent, what a plan covers, the calls whose price is not known, by day, conversation and model |

What an agent does and remembers is changed by telling it, not on these pages ([Ghost Bot](/docs/concepts/resident-agent/)).

## Settings

**Settings** (Ctrl+,) opens over the window and has what holds for the whole computer. A change is saved as you make it and says **Saved**, or why it was not. The settings few people need are under **Advanced** at the end of their page.

| Page | What is there |
|---|---|
| General | Language, theme, notifications, starting with the computer |
| Models & External Agents | The models that are kept, under their sources, the default one, and the external agents; **Add a source** |
| Command-line Tasks | What tasks ask before they do it, their limits, the real mouse and keyboard, and what they see of your other windows ([Permissions](/docs/configure/permissions/)) |
| Rules | Your own `AGENTS.md`, and the `AGENTS.md` and `CLAUDE.md` of the connected folders |
| Skills | The skills that tasks use |
| MCP | The MCP servers |
| Modules | Installed packages, and the registry to search and install from |
| Data & About | The version, **Check for updates**, and which `the-harness` a terminal runs |

A *task* is a conversation of `the-harness run`, a coding session or a subtask ([Sessions](/docs/use/sessions/)), not the conversation with an agent.

## Keyboard

On macOS, use Cmd where Ctrl is written. Ctrl+/ shows this list in the app.

| Key | What it does |
|---|---|
| Ctrl+1 to Ctrl+5 | Messages, Workspace, Calendar, Customize, Moments |
| Ctrl+K or Ctrl+P | Search and commands: any page, workspace, conversation, message or action by name |
| Ctrl+/ | The list of shortcuts |
| Ctrl+, | Settings |
| Ctrl+B | Hide or show the left column |
| Ctrl+J | Open or close the panel on the right |
| Ctrl+` | Open or close the terminal |
| Alt+Left, Alt+Right | The window before, the next one |
| Ctrl+F | Find in this conversation, or in the calendar |
| Ctrl+Up, Ctrl+Down | On the Messages page, the conversation above or below |
| Ctrl+Shift+F | Search the conversations |
| Alt+A (⌃⌘A on macOS) | Screenshot |
| Esc | Close or cancel what is open; with nothing open, stop |
| Enter, Shift+Enter | Send; a new line |
| Up, Down | In an empty composer, the messages you sent |
| Alt+Up, Alt+Down | On a workspace in the list: move it |

In the calendar, single keys work while nothing is being typed:

| Key | What it does |
|---|---|
| D, W, M (or 1, 2, 3), Y, A | Day, week, month, year, schedule |
| T | Today |
| J or N, K or P | Next, previous day, week, month or year |
| G | Go to a date |
| C | Create an entry |
| Enter, E | On an entry: its card; edit it |
| Delete or Backspace | Delete the entry (can be undone) |
| Z | Undo the last change |
| / | Search the calendar |
| R | Refresh |

Dialogs take Enter for their main button and Esc to cancel, and Tab moves through every
control. Opened in a browser tab instead of the desktop app, the browser keeps a few keys
for itself (Ctrl+1 to Ctrl+5, Ctrl+P).
