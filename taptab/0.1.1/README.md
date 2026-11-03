# taptab

An inbox of agents. Each topic is a conversation of the agent; each turn it ends is a mail with one decision and the option it recommends. Tab takes that option and opens the next mail.

## Install

```bash
harness taptab
```

`harness taptab` installs the package the first time and opens the inbox in your browser. It is a page of the session host, on this computer only, like the app's: topics started in taptab are listed in the app and in `harness sessions`, and the other way round.

## Use

- **New topic**: say what to do, choose the model and its thinking effort under the box, send.
- **The inbox**: every conversation that waits for you, newest first, with its model, topic, subject and the start of its message. The sidebar lists every topic: a dot when it waits for you, a ring while it works.
- **A mail**: earlier messages fold into one line each; the newest is open, its question and options under it.
- **Keys** (outside a text box):

  | Key | |
  |---|---|
  | Tab | take the recommended option, open the next mail; a mail without options is marked read |
  | 2, 3 | take another option |
  | Enter | confirm: what cannot be undone (paying, deleting, sending) and approvals take Enter, Tab only passes them by |
  | r | reply |
  | ↑ ↓ | the previous or next mail |
  | Esc | back to the inbox |

  When the inbox is empty, the new topic page opens.
- **Undo**: an answer waits five seconds before it is sent; **Undo** on its notice takes it back.
- **Reply**: an answer of your own, as many rounds as you like; each turn of the agent is a new mail in the same thread.
- **The sender**: click the model's name to give the conversation another model, or another thinking effort, from its next call on.
- **Forward**: send the mail to another model with a note. It starts a conversation of its own in the same topic.
- **Star** a topic to find it under **Starred**.
- **Approvals**: when the agent waits for your approval (a program, your mouse and keyboard), the mail says what it wants to do; Enter approves, 2 rejects.

The agent of a taptab topic is the app's agent with one more skill, `decide`, and a few lines on writing each turn as a mail (`profiles/taptab.toml`). Conversations started anywhere else do not have them; they show in the inbox too, without options.

## Settings

The **taptab** section of Settings (`harness settings`, the app, the TUI):

| Key | Default | |
|---|---|---|
| `taptab.undo_seconds` | 5 | seconds an answer waits before it is sent |
| `taptab.models` | | more model ids for the model menus, separated by commas |

The models offered are the one you chose for harness, these, and your provider's suggestions; **More models** takes any id of your provider.

## Options

```bash
harness taptab --port 9000 --no-browser
```

`--no-browser` prints the address (with the session key) instead of opening it.

## Limits

- The page is for a desktop browser; there is no terminal inbox yet.
- Thinking effort reaches each provider in the field it reads; a model that ignores it thinks as it always does.
- A session host that started before taptab was installed is restarted by `harness taptab` when no session is open; with sessions open, end them first.
