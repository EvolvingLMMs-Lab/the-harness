"""A conversation's records as lines for a terminal (the-harness run, the-harness replay, a session's
last lines), each after the path of its lane on the timeline (core/lanes.py: model, e0,
e0/e2, env); and the commands the user gives a conversation, one table for the terminal
chat (tui/) and the-harness run rpc.

The commands carry the names people know from Claude Code (its commands page), with its
aliases, and Hermes's names for what Claude Code does not have (its slash-commands page):
find(word) gives the command a name or an alias stands for."""

from typing import NamedTuple

from harness.runtime.safety.input import REMEMBER as KEPT
from .texts import t
from .transcript import TextTranscript as Printer, item_lines as item_lines, record_lines as record_lines


class Command(NamedTuple):
    """A word the user gives a conversation: its `method`, called with `fixed` and the values
    for `takes` (a terminal gives the words after it to the first); `words`, `note`: its help, the
    note as texts.py ("commands") has it; `aliases`: other words for it. One without a method is the terminal chat's own
    (tui/commands.py do_<name>). A `hidden` one is a word of the-harness run rpc only: the chat
    neither lists it nor takes it (an alias of the same name wins there). `identity`: the
    words of one that is another thing in a conversation with an identity, with a note of its own."""

    method: str = ""
    fixed: dict = {}
    takes: tuple = ()
    words: str = ""
    note: str = ""
    aliases: tuple = ()
    hidden: bool = False
    identity: str | None = None


# The commands, the same in the terminal chat (/stop, ...) and the-harness run rpc
# ({"type": "pause"}, those with a method).
COMMANDS = {
    "help": Command(),
    "clear": Command(aliases=("reset", "new")),
    "resume": Command(words="[conversation]", aliases=("continue",)),
    "sessions": Command(),
    "branch": Command(),
    "rename": Command(words="[name]"),
    "model": Command(words="[model]", aliases=("models",)),
    "effort": Command(words="[level]"),
    "login": Command(),
    "logout": Command(),
    "status": Command(words="[stop]", aliases=("host",)),
    "usage": Command(words="[week | month | limit DOLLARS | fill]", aliases=("cost", "stats")),
    "config": Command(words="[key=value ...]", aliases=("settings",)),
    "permissions": Command(aliases=("allowed-tools",)),
    "mode": Command(words="[plan | ask | auto | full]"),
    "plan": Command(),
    "ask": Command(),
    "auto": Command(),
    "full": Command(),
    "keybindings": Command(),
    "terminal-setup": Command(),
    "tree": Command(),
    "blackboard": Command(),
    "memory": Command(words="[N]", aliases=("instructions",)),
    "skills": Command(),
    "library": Command(),
    "agents": Command(words="[on]"),
    "init": Command(words="[guidance]"),
    "diff": Command(),
    "copy": Command(words="[N]"),
    "export": Command(words="[filename]"),
    "doctor": Command(),
    "update": Command(),
    "version": Command(),
    "calendar": Command(),
    "commons": Command(words="[room | send <room> <text> | react/unreact <room> <id> <reaction> | new <room>]"),
    "showcase": Command(words="[list | view <id> | comment <id> <text> | remove <id>]"),
    "tasks": Command(words="[list | create <text> | claim <id>]"),
    "requests": Command(aliases=("consent",)),
    "workspaces": Command(words="[open <name> | connect <folder | host:folder> | disconnect <name> | main]", aliases=("workspace",)),
    "feeds": Command(words="[list | add <url> | poll | remove <id>]"),
    "channels": Command(aliases=("platforms",)),
    "mcp": Command(),
    "acp": Command(aliases=("external-agents",)),
    "ghost": Command(aliases=("agent", "profile")),
    "timeline": Command(),
    "transcript": Command(),
    "environment": Command(),
    "packages": Command(aliases=("plugin",)),
    "experiment": Command(words="<name> [task [seed]] [-- instruction]"),
    "learn": Command(words="[minutes] [topic]"),
    "stop": Command(aliases=("pause", "cancel")),
    "steer": Command("steer", takes=("text",), words="<text>"),
    "terminal": Command("terminal_input", takes=("text",), words="<text>"),
    "answer": Command(words="<request-id> <json>"),
    "merge": Command(),
    "handoff": Command(words="<agent> <context>"),
    "import": Command(words="<provider> <file>"),
    # remember: for physical input, once (or step: the default, not written), app, session or always.
    "approve": Command("confirm", fixed={"accept": True}, takes=("remember", "reason", "request_id"), words=f"[{' | '.join(KEPT[1:])}]", identity="[always]"),
    "deny": Command("confirm", fixed={"accept": False}, takes=("reason", "request_id"), words="[why]", aliases=("reject",), identity=""),
    "end": Command("close"),
    "exit": Command(aliases=("quit", "detach")),
    # Words of the-harness run rpc that the chat says otherwise (/stop; a message goes on after a stop).
    "pause": Command("pause", hidden=True),
    "cancel": Command("cancel", hidden=True),
    "continue": Command("resume", hidden=True),
    "reject": Command("confirm", fixed={"accept": False}, takes=("reason", "request_id"), words="[why]", hidden=True),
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

    merged = {name: found if found.hidden else found._replace(note=t("commands", name)) for name, found in COMMANDS.items()}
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
