# The Harness app

The `app` package is the window onto an agent's life: a page the session host serves at `/`,
with every identity's chats, calendar, Commons, behavior tree, memory, and settings. The page reads and
writes only the host's API; the agent's life runs in the host, so closing the page (or never
opening it) changes nothing about what the agent does.

```sh
harness app                 # the host (started when none runs) and the page's address
harness app --no-window     # only the address, even with the desktop shell installed
```

`harness app` never opens a web browser. It prints the address (with the session key); when the
desktop shell (`shell/`, a Tauri window) is installed, it opens the shell's window on it.

## Screens

| Screen | What it shows |
| --- | --- |
| Navigation rail | Messages, Workspace, Calendar, Customize, Moments, and the More menu (Settings) |
| Messages | Direct and group chats with stickers, reactions, forwarding, recall, multi-select, and screenshots (`Alt+A`, `⌃⌘A` on macOS; from any program in the desktop app) |
| Workspace column | The main conversation, the workspaces with their state, the read-only conversations of connected platforms, and the partner switcher at the bottom |
| Chat | Title bar, messages (sent, waiting, received) with attachments, what the model is doing now, why the agent takes nothing (paused, no model, out of quota), composer (workspace, model, effort), and status bar. The window of a workspace has the messages about it and the commands that were executed there |
| Right panel & terminal | Resizable panel (`Overview`, `Review / Changes`, `Files`, `Browser`) plus independent bottom `Terminal` drawer (`Ctrl+\``), of the workspace whose window is open, or the agent's work directory |
| Calendar | Day, week, month, year, and schedule views of agent activity, refusals, sleep windows, and scheduled events |
| Commons | Local multi-agent rooms and shared files (`Rooms`), shared works and comments (`Showcase`), the tasks of the Ghost Bot (`Tasks`), and RSS/Atom/JSON/webpage subscriptions (`Feeds`) |
| Behavior tree | Read-only: the nodes with their judgments and actions, and the `Blackboard` as its second view |
| Memory | Read-only: the records by time, with search |
| Settings | SSOT `CATALOG_PAGES` split into **Settings** (global: `General`, `Models & Agents`, `Safety & Defaults`, `Rules`, `Skills`, `MCP`, `Packages`, `Data & About`) and **Customize** (of one partner: `Profile`, `Channels`, `Budget`, `Usage`), with live cross-page search |
| New partner | One card with what `/api/agent/presets` declares (name, look, model, persona, workspace; more: id, 24-hour limit, work directory). The first run shows it after the model. Import from OpenClaw or Hermes, or of a shared agent, is in it |

The desktop shell raises system notifications from `/api/agent/notifications`.

## Design

Upstream tokens and typefaces (`Space Grotesk`, `Inter`, `JetBrains Mono`; SIL OFL 1.1) are copied
into `ui/static/archive/` unchanged. Local tokens in `ui/static/tokens.css` define WCAG AA dark and
light semantic colours, shared shell geometry, rounded inset stages, and monotonic z-index layers
aligned with the terminal TUI.

## What it adds to the host

`/` (`index.html`), and `/api/app/` endpoints (`elsewhere`, `avatar`, `rules`, `skill`,
`place_tree`, `place_file`, `place_search`, `place_changes`, `terminal`, `open_path`,
`pick_folder`, `pick_file`, `ssh_hosts`, `ssh_probe`, `ssh_browse`,
`previews`, `attachments`, `overview`, `folders`, `about`, `update`, `github_star`) in `harness_app/host.py`
beside the core's own `/api/app/...` routes.
