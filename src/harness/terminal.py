"""A conversation's records as lines for a terminal (the-harness run, the-harness replay, a session's
last lines), each after the path of its lane on the timeline (core/lanes.py: model, e0,
e0/e2, env); and the commands the user gives a conversation, one table for the terminal
chat (tui/) and the-harness run rpc.

The commands carry the names people know from Claude Code (its commands page), with its
aliases, and Hermes's names for what Claude Code does not have (its slash-commands page):
find(word) gives the command a name or an alias stands for."""

from typing import NamedTuple

from harness.runtime.safety.input import REMEMBER as KEPT
from .transcript import TextTranscript as Printer, item_lines as item_lines, record_lines as record_lines


class Command(NamedTuple):
    """A word the user gives a conversation: its `method`, called with `fixed` and the values
    for `takes` (a terminal gives the words after it to the first); `words`, `note`: its help;
    `aliases`: other words for it. One without a method is the terminal chat's own
    (tui/commands.py do_<name>). A `hidden` one is a word of the-harness run rpc only: the chat
    neither lists it nor takes it (an alias of the same name wins there). `identity`: the
    (words, note) of one that is another thing in a conversation with an identity."""

    method: str = ""
    fixed: dict = {}
    takes: tuple = ()
    words: str = ""
    note: str = ""
    aliases: tuple = ()
    hidden: bool = False
    identity: tuple = ()


# The commands, the same in the terminal chat (/stop, ...) and the-harness run rpc
# ({"type": "pause"}, those with a method).
COMMANDS = {
    "help": Command(note="Show help and available commands"),
    "clear": Command(aliases=("reset", "new"), note="Start a new conversation"),
    "resume": Command(words="[conversation]", aliases=("continue",),
                      note="Go on with an earlier conversation: the one named, or pick one"),
    "sessions": Command(note="The sessions that run, or an identity's conversations: switch to one"),
    "branch": Command(note="Begin another conversation from one of the messages of this one"),
    "rename": Command(words="[name]", note="Name the branch that is open"),
    "model": Command(words="[model]", aliases=("models",),
                     note="Switch the model: the one named, or pick one (the picker also edits the list)"),
    "effort": Command(words="[level]", note="Set the reasoning effort of the model"),
    "login": Command(note="Add a source of models: an agent signed in here, a provider's key, a local model"),
    "logout": Command(note="Remove a source of models and the key kept for it"),
    "status": Command(words="[stop]", aliases=("host",),
                      note="Version, model, identity and session host; stop: end the session host (and what runs in it)"),
    "usage": Command(words="[week | month | limit DOLLARS | fill]", aliases=("cost", "stats"),
                     note="What the identity spent: today, 7 days, 30 days; limit, fill: its quota"),
    "config": Command(words="[key=value ...]", aliases=("settings",),
                      note="Open the settings, or set one directly (an external agent's option too)"),
    "permissions": Command(aliases=("allowed-tools",), note="The approval rules"),
    "mode": Command(words="[plan | ask | auto | full]", note="Show or set the default execution mode"),
    "plan": Command(note="Execution mode: read-only"),
    "ask": Command(note="Execution mode: confirm before edits and commands"),
    "auto": Command(note="Execution mode: auto inside the workspace"),
    "full": Command(note="Execution mode: full access, no prompts"),
    "keybindings": Command(note="Open your keyboard shortcuts file"),
    "terminal-setup": Command(note="Install a Shift+Enter key binding for newlines in VS Code, Cursor, Windsurf, "
                                   "Alacritty or Zed"),
    "tree": Command(note="The identity's behavior tree"),
    "blackboard": Command(note="The identity's blackboard"),
    "memory": Command(words="[N]", aliases=("instructions",),
                      note="An identity's memory; in a session, the instruction files (N: open that one)"),
    "skills": Command(note="The skills on this computer"),
    "library": Command(note="This conversation's memory and the libraries"),
    "agents": Command(words="[on]", note="The sub-agents of this conversation: open one, stop one; on: let it "
                                         "start them"),
    "init": Command(words="[guidance]", note="Scan the project and create or refine AGENTS.md"),
    "diff": Command(note="The uncommitted changes of this coding session"),
    "copy": Command(words="[N]", note="Copy the last response to the clipboard (N: the Nth latest)"),
    "export": Command(words="[filename]", note="Export this conversation as plain text: to the file, or pick"),
    "doctor": Command(note="Check this installation: what is missing and how to fix it"),
    "update": Command(note="Whether a newer version is out, and how to get it"),
    "version": Command(note="The version of The Harness and where it runs"),
    "calendar": Command(note="The identity's calendar by day, week and month"),
    "commons": Command(words="[room | send <room> <text> | react/unreact <room> <id> <reaction> | new <room>]",
                       note="Commons rooms: list, read, send, react, create"),
    "showcase": Command(words="[list | view <id> | comment <id> <text> | remove <id>]", note="Showcase works"),
    "tasks": Command(words="[list | create <text> | claim <id>]", note="Tasks of this identity"),
    "requests": Command(aliases=("consent",), note="What waits for consent, and where commands are allowed"),
    "workspaces": Command(words="[open <name> | connect <folder | host:folder> | disconnect <name> | main]", aliases=("workspace",),
                          note="Workspaces of this identity"),
    "feeds": Command(words="[list | add <url> | poll | remove <id>]", note="Feed subscriptions"),
    "channels": Command(aliases=("platforms",), note="The identity's channel accounts"),
    "mcp": Command(note="The MCP servers: list, add, test, turn off, remove"),
    "acp": Command(aliases=("external-agents",), note="The external agents (ACP): add, test, remove"),
    "ghost": Command(aliases=("agent", "profile"), note="Ghost Bots (identities): use, new, rename, pause, delete"),
    "timeline": Command(note="The timeline of this conversation: who did what when"),
    "transcript": Command(note="The transcript: every step in detail"),
    "environment": Command(note="Where this conversation works; choose where the next one does"),
    "packages": Command(aliases=("plugin",),
                        note="The installed packages and the registry's: install, update, turn off, remove"),
    "experiment": Command(words="<name> [task [seed]] [-- instruction]",
                          note="A conversation of an experiment's task on its worker (the eval package's)"),
    "learn": Command(words="[minutes] [topic]", note="Start a conversation that learns its environment"),
    "stop": Command(aliases=("pause", "cancel"), note="Stop what runs, as Esc does"),
    "steer": Command("steer", takes=("text",), words="<text>", note="Redirect an external agent's turn"),
    "terminal": Command("terminal_input", takes=("text",), words="<text>", note="Send raw input to an external "
                                                                                "agent's terminal"),
    "answer": Command(words="<request-id> <json>", note="Answer the agent's form, or decline with null"),
    "merge": Command(note="Merge the work of a closed coding session"),
    "handoff": Command(words="<agent> <context>", note="Start a new agent with the context you supply. (Not "
                                                        "Hermes's /handoff, which moves a session to a channel.)"),
    "import": Command(words="<provider> <file>", note="Open a native session transcript of another agent read-only"),
    # remember: for physical input, once (or step: the default, not written), app, session or always.
    "approve": Command("confirm", {"accept": True}, ("remember", "reason", "request_id"), f"[{' | '.join(KEPT[1:])}]",
                       "Allow what waits; for physical input, keep it for the app, the session or always",
                       identity=("[always]", "Allow what waits: this once, or always")),
    "deny": Command("confirm", {"accept": False}, ("reason", "request_id"), "[why]", "Refuse what waits, saying why",
                    aliases=("reject",), identity=("", "Refuse what waits")),
    "end": Command("close", note="End the conversation; the evaluator scores an episode"),
    "exit": Command(aliases=("quit", "detach"), note="Leave the chat; what runs goes on in the background"),
    # Words of the-harness run rpc that the chat says otherwise (/stop; a message goes on after a stop).
    "pause": Command("pause", note="stop at the next step", hidden=True),
    "cancel": Command("cancel", note="end the turn that runs; the conversation waits for the next message",
                      hidden=True),
    "continue": Command("resume", note="go on after a pause", hidden=True),
    "reject": Command("confirm", {"accept": False}, ("reason", "request_id"), "[why]", "refuse it, saying why",
                      hidden=True),
}
# The command each other word stands for in the chat.
ALIASES = {alias: name for name, found in COMMANDS.items() if not found.hidden for alias in found.aliases}
# Other words for a remember value.
REMEMBER = {"step": "once"}
# The words /approve takes: what an answer keeps beyond the one step (runtime/safety/input.py REMEMBER).
APPROVE_WORDS = KEPT[1:]


def all_commands() -> dict[str, Command]:
    """Built-in COMMANDS merged with package-contributed TUI chat_commands (extensions.py)."""
    from .extensions import chat_commands

    merged = dict(COMMANDS)
    for row in chat_commands(surface="tui"):
        name = row["name"]
        if name not in merged:
            merged[name] = Command(
                words=row.get("words", ""),
                note=row.get("note", ""),
                aliases=tuple(row.get("aliases") or ()),
            )
    return merged


def find(word: str):
    """(name, Command) of the chat's command `word` (its name or an alias), or None."""
    name = ALIASES.get(word, word)
    found = COMMANDS.get(name)
    if found is not None:
        return None if found.hidden else (name, found)
    from .extensions import chat_commands

    key = str(word or "").strip().lower()
    for row in chat_commands(surface="tui"):
        if key == row["name"] or key in (row.get("aliases") or ()):
            return (
                row["name"],
                Command(
                    words=row.get("words", ""),
                    note=row.get("note", ""),
                    aliases=tuple(row.get("aliases") or ()),
                ),
            )
    return None


def command(conversation, name: str, values: dict | None = None) -> None:
    """Do COMMANDS[name] on `conversation` with the user's `values` of its `takes` (empty ones
    left out); KeyError for a name that is none."""
    found = COMMANDS[name]
    given = {key: REMEMBER.get(value, value) if key == "remember" else value for key, value in (values or {}).items()
             if key in found.takes and value not in (None, "")}
    getattr(conversation, found.method)(**found.fixed, **given)
