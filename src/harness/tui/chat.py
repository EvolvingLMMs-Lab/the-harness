"""The terminal chat: the conversation printed into the terminal's scrollback (rich), and a
live region under it (prompt_toolkit) laid out as Claude Code's: the messages that wait, the
reply while it is written, a line that says it works and for how long, an approval's
choices when one waits, the input box, and under it a hint, the status (identity, model,
today's spending) and, in a session, the approval level.

Using it is using Claude Code (interactive-mode page): Enter sends; Shift+Enter, Ctrl+J,
Alt+Enter and \\ then Enter start a new line; a paste never sends; the readline keys edit;
Up and Down move in a draft of several rows, then walk this directory's history; Ctrl+R
searches it; / lists the commands, @ completes files, ! runs a command here, ? on an empty
input shows the keys. Esc stops what runs and keeps what it did, Ctrl+C interrupts, then clears, then leaves,
Ctrl+O is the transcript, Ctrl+T the timeline, Shift+Tab the approval level and Alt+P
another model. The keys are actions of a keymap the user can change (keymap.py), read by
keys.py; the editing itself is editing.py, the history history.py, the commands commands.py.

Nothing starts until the first message: then `start(text, files, log)` gives the host and a
conversation of the app's agent.

With an agent identity (the agent package; the-harness --identity) the chat is the conversation
with it on the session host (tui/agent.py), the same one the app, the command line and Python
show. /sessions shows its conversations on connected platforms, which are read here only, and
what comes in them is told in lines starting with "—"."""

import asyncio
import difflib
from http.client import HTTPException
import io
from itertools import zip_longest
import locale
import os
from pathlib import Path
from ..settings import ChoiceRequired
import re
import subprocess
import sys
import threading
import time

from prompt_toolkit.application import Application, get_app_session, in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.document import Document
from prompt_toolkit.enums import EditingMode
from prompt_toolkit.filters import Condition, has_completions, vi_insert_mode
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.key_binding import DynamicKeyBindings, KeyBindings
from prompt_toolkit.key_binding.vi_state import InputMode
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, ScrollOffsets, VSplit, Window, WindowAlign
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.menus import CompletionsMenuControl
from prompt_toolkit.layout.processors import Processor, Transformation
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from rich.console import Console
from rich.syntax import Syntax
from rich.text import Text
from rich.theme import Theme

from .. import transcript
from ..agent_text import took_text
from ..core import format as formats
from harness.runtime.safety.approval import say
from ..core.lanes import Lanes
from ..host.client import HostGone, RemoteError
from ..host.sessions import ENDED, word
from ..paths import data
from ..problems import Problem, lines as problem_lines
from .. import extensions, requests, spending
from ..agent_text import context_text, tokens_text
from harness.runtime.learning.active import progress_line
from ..terminal import APPROVE_WORDS, all_commands, command, find, item_lines
from ..texts import TEXTS, t
from ..words import speak, spoken, word as called
from . import agent as life
from . import editing, keymap as keymaps, keys, steps, terminal_setup, views
from .answer import Answer
from .line import Line
from .commands import Commands, environment_name
from .history import History
from .settings import choice_name

STYLE = Style.from_dict({"rule": "#585858", "status": "#8a8a8a", "status.state": "bold", "status.busy": "#d7875f",
                         "status.wait": f"bold {views.AMBER}", "status.hint": "#6c6c6c", "placeholder": "#6c6c6c",
                         "mode": "#af87ff", "queued": "#6c6c6c", "shell": "#d75f87",
                         "ask": "bold", "ask.title": f"bold {views.AMBER}", "ask.selected": "bold #5f87ff", "ask.why": "#8a8a8a",
                         "help": "#8a8a8a", "search": "#8a8a8a",
                         "completion-menu": "bg:default #8a8a8a",
                         "completion-menu.completion": "bg:default #8a8a8a",
                         "completion-menu.completion.current": "bg:default #5f87ff bold",
                         "completion-menu.meta.completion": "bg:default #6c6c6c",
                         "completion-menu.meta.completion.current": "bg:default #5f87ff"})


def console(color_system, **more) -> Console:
    """What the chat prints on, into the terminal or a text that is drawn there."""
    return Console(force_terminal=True, legacy_windows=False, highlight=False, soft_wrap=False, color_system=color_system,
                   theme=Theme({"yellow": views.AMBER}), **more)


# Rich styles of the roles of transcript items (transcript.items).
ROLES = {"task": "bold", "you": "bold", "call": "dim", "thinking": "dim italic", "code": "#5f87ff", "skill": "magenta",
         "result": "green", "verifier": "cyan", "note": "yellow", "turn": "dim", "outcome": "bold green", "end": "bold",
         "error": "red", "entry": "green", "output": "dim"}
# A sub-agent's colour, by its name.
AGENT_COLOURS = ("magenta", "cyan", "green", "yellow", "bright_blue", "bright_magenta")
# Items of a program (its steps, entries, output): in the transcript (Ctrl+O), not in the chat.
DETAILS = {"skill", "skill_step", "entry_start", "entry_claims", "entry_end", "skill_failed", "result", "output",
           "cell_error", "unhandled"}
# Items of the timeline (transcript.items with timeline) the chat leaves out: its calls and
# their usage, how the run ended inside.
TIMELINE = {"call", "usage", "call_set_aside", "compaction", "malformed_dropped", "library_loaded",
            "policy_to_end", "wrap_up", "cleanup_error"}
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
# Seconds within which a second Ctrl+C or Ctrl+D leaves, and a second Esc clears the input
# (Claude Code: "a second press within 800ms exits").
TWICE = 0.8
# The status of a conversation whose session host does not answer, and the seconds between two looks whether it does again.
LOST = "LOST"
RECONNECT = 1.0
FILE = re.compile(r'@"([^"]+)"|@(\S+)')
# approvals.programs, in the order Shift+Tab goes through it.
LEVELS = ("ask_each", "ask_once_session", "allow", "never")
# Records of a conversation kept for the transcript (Ctrl+O).
KEPT = 5000
# Messages that wait, as many as the live region shows.
WAITING_ROWS = 5
# The turns the transcript opens on (Ctrl+E there shows them all).
LAST_TURNS = 3
# Commands of a session with another agent (a coding agent, a terminal agent).
SESSION = ("terminal", "answer", "handoff", "steer")
# Commands of a session of the app's agent, which the conversation with an identity has not.
OWN = ("clear", "learn", "init", "agents", "environment", "diff", "merge", "mode", "plan", "ask", "auto", "full", "end", "timeline")
# Commands of the conversation with an identity, which a session has not.
IDENTITY = ("branch", "rename")


class Chat(Commands):
    """One terminal chat; run() returns once the user leaves."""

    # Whether the host parked the conversation shown for its workspace (its next message continues it).
    parked = False
    # What a chat built without __init__ (tests) still has.
    ask = search = stash = live = waiting = since = None
    help = interrupted = vim = False
    seen = answers = skills = unsent = requests = ()
    elsewhere = 0
    put_off = answering = frozenset()
    level = "ask_once_session"
    lang = "en"
    exec_mode = "auto"

    def __init__(self, conversation=None, records=None, *, host=None, start=None, input=None, output=None):
        self.conversation, self.records, self.host, self.start = conversation, records, host, start
        self.status = None  # the conversation's last status; "starting" while it is created
        self.before_start = None  # the status before "starting": back to it when the start is cancelled or fails
        self.generation = 0
        self.stop = threading.Event()
        self.pending = []  # messages typed while the conversation was created
        self.waiting = None
        self.printed = []  # every renderable printed into the scrollback, in order (_resized prints them again)
        self.printed_size = None  # the terminal size the scrollback was last printed for
        self.help = False
        # What waits for the user's approval: {what, why, options, at, no (the option that Esc is), note, request_id, draft}.
        self.ask = None
        self.requests, self.elsewhere = [], 0  # what the identity requests here and waits for (requests.py), and how many it does elsewhere
        self.put_off, self.answering = set(), set()  # of these, those that were put off, and those whose answer is on its way
        self.echoed = []  # FIFO queue of messages printed when sent: their records are not printed again
        self.interrupted = False  # asked to stop, not stopped yet
        self.starting = None  # what starting the first message's conversation says now
        self.armed = {}  # key: when it was last pressed (twice to leave, Esc Esc)
        self.model, self.workspace = None, None
        # The agent identity its conversations run as ({id, name, runtime}), or None.
        self.identity = getattr(start, "identity", None)
        self.model_entry = getattr(start, "model_entry", None)
        self.model_effort = getattr(start, "model_effort", None)
        self.model_options = None
        self.environment = None  # (kind, folder) picked with /environment for the next conversation
        self.agents_on = False  # /agents on before a conversation starts: on in the next one
        self.learning = None  # where a conversation that learns its environment stands (runtime/learning/active.py progress())
        self.lanes = Lanes()
        self.seen = []  # the conversation's records, for the transcript
        self.answers = []  # what it answered, newest last (/copy)
        self.skills = []  # the skills callable as /name: (name, what it is)
        self.since = None  # when the turn that runs began
        self._reset()
        self._refresh_next_model(initial_name=getattr(start, "model_name", None))
        self.history = History(data(), Path.cwd())
        self.attachments = editing.Attachments()
        self.keymap = keymaps.load(data())
        self.stamps = (keymaps.stamp(data()), _stamp(data() / "config.toml"))
        self._read_settings()
        # sys.stdout when it prints: patch_stdout's, above the live region.
        self.console = console("truecolor" if os.environ.get("WT_SESSION") or os.environ.get("COLORTERM") in ("truecolor", "24bit") else "256")
        self.buffer = Buffer(multiline=True, completer=Completions(self), complete_while_typing=True)
        self.buffer.on_text_changed += lambda _: self._next_request()
        self.app = self._application(input, output)
        self.bound = self._bindings()

    # The live region.

    def _application(self, input=None, output=None) -> Application:
        prompt = lambda line, wrap: [("class:shell" if self.buffer.text.startswith("!") else "class:rule",  # noqa: E731
                                      "› " if line == 0 and not wrap else "  ")]
        field = Window(BufferControl(self.buffer, input_processors=[Placeholder(self)]), height=self._input_height,
                       wrap_lines=True, get_line_prefix=prompt, dont_extend_height=True)
        rule = Window(height=1, char="─", style=lambda: "class:shell" if self.buffer.text.startswith("!") else "class:rule")
        # The completions under the input, as many lines as there are (at most 8).
        menu = ConditionalContainer(Window(Offered(), height=lambda: min(len(
            self.buffer.complete_state.completions), 8) if self.buffer.complete_state else 1, scroll_offsets=ScrollOffsets(1, 1),
            dont_extend_width=True, style="class:completion-menu"), has_completions)
        def line(left, right):
            return VSplit([Window(FormattedTextControl(left), height=1),
                           Window(FormattedTextControl(right), height=1, dont_extend_width=True, align=WindowAlign.RIGHT)])

        footer = line(self._hint, self._status)
        def part(text, when, **options):
            return ConditionalContainer(Window(FormattedTextControl(text), **options), Condition(when))

        body = HSplit([part(self._waits, lambda: bool(self.unsent), dont_extend_height=True),
                       part(self._writing, lambda: bool(self.live and self.live["text"]), dont_extend_height=True),
                       part(self._thinking_live, self._show_live_thinking, dont_extend_height=True),
                       part(self._working, self._busy, height=1),
                       part(self._asking, lambda: self.ask is not None, dont_extend_height=True),
                       rule, field, rule,
                       part(self._searching, lambda: self.search is not None, height=1),
                       menu, footer, part(self._mode, lambda: not self._identity_chat() or self._rule() is not None, height=1),
                       part(self._keys, lambda: self.help, dont_extend_height=True)])
        app = Application(Layout(body, focused_element=field), key_bindings=DynamicKeyBindings(lambda: self.bound),
                          style=STYLE, full_screen=False, refresh_interval=0.25, erase_when_done=True,
                          input=input if input is not None else keys.console_input(), output=output,
                          editing_mode=EditingMode.VI if self.vim else EditingMode.EMACS)
        if sys.platform == "win32" and hasattr(app.output, "get_win32_screen_buffer_info"):
            from .renderer import WindowsInlineRenderer

            app.renderer = WindowsInlineRenderer(app.renderer.style, app.output,
                                                 cpr_not_supported_callback=app.cpr_not_supported_callback)
        else:
            # A resize prints the chat again (_resized). tmux does not always deliver SIGWINCH for
            # each change, so the size is also polled; _resized acts once per size.
            app._on_resize = self._resized
            app.terminal_size_polling_interval = 0.2
        app.timeoutlen, app.ttimeoutlen = 0.3, 0.05
        return app

    def _columns(self) -> int:
        return self.app.output.get_size().columns

    def _input_height(self):
        return min(12, len(editing.rows(self.buffer.text, max(1, self._columns() - 2))))

    def _busy(self) -> bool:
        return (self.status in ("RUNNING", "starting") or self.status != LOST and bool((self.live or {}).get("step"))) and self.ask is None

    def _working(self):
        """The line over the input while it works: what it does, for how long, how to stop it."""
        now = time.time()
        frame = SPINNER[int(now * 8) % len(SPINNER)]
        if self.status == "starting":
            words, stop = f"{self.starting or t('doing', 'starting')}…", ""
        elif self.interrupted:
            words, stop = t("doing", "stopping"), ""
        else:
            label = steps.doing(self.live) if self.live else ""
            words = label or t("doing", "thinking" if self.live and not self.live["text"] else "working")
            key = self.keymap.key("chat:cancel") if self.status == "RUNNING" else ""
            stop = t("doing", "stop it", key=key) if key else ""
        since = ((self.live or {}).get("step") or {}).get("time") or (self.live or {}).get("since") or self.since
        if since is None:
            since = self.since = now
        hint = f"({' · '.join(filter(None, (took_text(int(now - float(since))), tokens_text((self.live or {}).get('used')))))}{stop})"
        words = formats.shorten(words, max(self._columns() - formats.cells(hint) - 4, 20))
        return [("class:status.busy", f"{frame} {words} "), ("class:status.hint", hint)]

    def _waits(self):
        """The messages that wait until the identity goes on, each on a line."""
        room = max(self._columns() - 16, 10)
        out = []
        for row in self.unsent[:WAITING_ROWS]:
            first, _, more = str(row.get("text") or "").partition("\n")
            out += [("class:queued", f"› [{called('message', 'waiting')}] {formats.shorten(first, room)}" + (" …" if more else "")), ("", "\n")]
        if len(self.unsent) > WAITING_ROWS:
            out += [("class:queued", t("doing", "and more", count=len(self.unsent) - WAITING_ROWS)), ("", "\n")]
        return out[:-1]

    def _show_live_thinking(self) -> bool:
        """Whether the bounded live reasoning pane should render above `_working()`."""
        return (
            getattr(self, "thinking_mode", "collapsed") == "expanded"
            and bool(self.live and not self.live.get("text") and str(self.live.get("reasoning") or "").strip())
        )

    def _thinking_live(self):
        """In-flight reasoning streamed above `_working()` when `general.thinking == 'expanded'`."""
        size = self.app.output.get_size()
        reasoning = str((self.live or {}).get("reasoning") or "").strip()
        max_rows = min(12, max(3, size.rows - 14))
        lines = reasoning.splitlines()[-max_rows:]
        text = "\n".join(lines)
        kept = self.__dict__.get("_thought_written")
        if not kept or kept[0] != (text, size.columns):
            stream = io.StringIO()
            console(self.console.color_system, file=stream, width=size.columns).print(Text(text, style="dim italic"))
            kept = self._thought_written = ((text, size.columns), stream.getvalue().rstrip("\n").split("\n"))
        return ANSI("\n".join(kept[1][-max_rows:]))

    def _writing(self):
        """The reply while it is written: its last rows, as the Markdown read so far."""
        size = self.app.output.get_size()
        text = self.live["text"]
        kept = self.__dict__.get("_written")
        if not kept or kept[0] != (text, size.columns):
            stream = io.StringIO()
            console(self.console.color_system, file=stream, width=size.columns).print(Answer(text))
            kept = self._written = ((text, size.columns), stream.getvalue().rstrip("\n").split("\n"))
        return ANSI("\n".join(kept[1][-max(3, size.rows - 14):]))

    def _status(self):
        """The right of the line under the input: the conversation's state when it is not simply ready, then the
        identity, the model, what the identity spent and may spend, and the context that the model had last."""
        status = self.status
        state, context = None, ""
        if status == LOST:
            state = ("class:status.wait", "● " + t("status", "not connected"))
        elif status == "WAITING_FOR_CONFIRMATION" or self.ask is not None or self.requests or self.elsewhere:
            state = ("class:status.wait", "● " + t("status", "waits for you"))
        elif status not in (None, "IDLE", "RUNNING", "starting"):
            state = ("class:status.state", "● " + word(status))
        if isinstance(self.conversation, life.AgentChat):
            title = t("status", "read only", title=self.conversation.title) if self.conversation.read_only else self.conversation.title if self.conversation.about or self.conversation.is_branch else None
            effort = getattr(self.conversation, "effort", None) or self.model_effort
            opts = getattr(self.conversation, "model_options", None) or self.model_options
            opts_label = ", ".join(f"{k}={v}" for k, v in opts.items()) if isinstance(opts, dict) and opts else None
            now = self.conversation.life
            context = context_text(list(self.conversation.steps.works.values()))
            parts = [self._identity_part(), life.state_text(now), title, self.model, effort, opts_label, *life.spend(now), life.presence_text(now)]
        else:
            # Learning the environment first: the line is cut at the terminal's width.
            parts = [progress_line(self.learning, short=True) if self.learning else None, self._identity_part(),
                     self.model, self.workspace or (self.environment[0] if self.environment and
                                                    self.conversation is None else None),
                     t("status", "session", session=self.session) if self.session else None]
        out = [state] if state else []
        # What the hint leaves of the line. When not all fits, the model has its short name (without its provider), and then a part that does not fit
        # is left out.
        parts = [part for part in parts if part]
        room = self._columns() - get_cwidth("".join(text for _, text in self._hint())) - 3 - (get_cwidth(state[1]) if state else 0)

        def fits(parts):
            return sum(get_cwidth(part) + 3 for part in parts) - (0 if out else 3) <= room

        if context and fits([*parts, context]):  # the first that is left out
            parts.append(context)
        whole = fits(parts)
        for part in parts:
            between = 3 if out else 0
            if part == self.model and not whole:
                part = part.rsplit("/", 1)[-1]
            if get_cwidth(part) + between <= room:
                out.append(("class:status", (" · " if out else "") + part))
                room -= get_cwidth(part) + between
        return out + [("", " ")]

    def _identity_part(self):
        """The identity the chat runs as, in the status line; in a session with what it spent today."""
        identity = getattr(self, "identity", None)
        if not identity:
            return None
        name = identity["name"] if identity["name"] == identity["id"] else f"{identity['name']} ({identity['id']})"
        if isinstance(getattr(self, "conversation", None), life.AgentChat):
            return name
        spent = self._spent()
        return f"{name} · {spending.line(spent)}" if spent else name

    def _spent(self):
        """Today's spending of the identity's account, read at most every two seconds."""
        identity = getattr(self, "identity", None)
        if not identity or not identity.get("account"):
            return None
        kept = getattr(self, "_spent_kept", None)
        if kept is None or time.monotonic() - kept[0] > 2:
            try:
                kept = (time.monotonic(), spending.Account(identity["account"]).day())
            except OSError:
                kept = (time.monotonic(), None)
            self._spent_kept = kept
        return kept[1]

    def _hint(self):
        """The left of the line under the input, as Claude Code's footer says it."""
        if self.waiting is not None:
            return [("class:status.wait", t("hint", "cancel"))]
        leave = self.armed.get("leave")
        if leave and time.time() - leave[1] < TWICE:
            return [("class:status.wait", t("hint", "leave", key=leave[0]))]
        if self.search is not None:
            return []
        if self.buffer.text.startswith("!"):
            return [("class:shell", t("hint", "shell"))]
        if self.vim:
            mode = t("hint", "insert") if self.app.vi_state.input_mode in (InputMode.INSERT, InputMode.INSERT_MULTIPLE) else \
                t("hint", "replace") if self.app.vi_state.input_mode in (InputMode.REPLACE, InputMode.REPLACE_SINGLE) else t("hint", "normal")
            return [("class:status.hint", f"  -- {mode} --")]
        if self.stash is not None:
            return [("class:status.hint", t("hint", "stashed"))]
        return [("class:status.hint", "" if self.buffer.text else t("hint", "shortcuts"))]

    def _mode(self):
        """The approval level, and the key that changes it: in the conversation with an identity whether it executes commands without asking."""
        key = self.keymap.key("chat:cycleMode")
        level = t("status", "approvals", level=choice_name("approvals", "programs", self.level)) if not self._identity_chat() else \
            t("line", "about", what=requests.program_text(requests.EXECUTE), said=requests.rule_text(self._rule()))
        return [("class:mode", f"  ⏵⏵ {level}"),
                ("class:status.hint", t("hint", "cycle", key=key) if key else "")]

    def _searching(self):
        search = self.search
        return [("class:search", (t("hint", "no prompt") if search["failed"] else t("hint", "prompts")) + search["query"])]

    def _asking(self):
        """An approval as Claude Code asks a permission: what it is about to do, why it waits
        for you, the answers by number, and a line for a note when Tab opened one."""
        ask = self.ask
        what = ask["what"].replace("\n", "\n  ")
        out = [("class:ask.title", t("approval", "title")), ("class:ask", f"  {what}\n")]
        if ask.get("why"):
            out.append(("class:ask.why", f"  {ask['why']}\n"))
        out.append(("", t("approval", "proceed")))
        for number, (_, words) in enumerate(ask["options"], 1):
            selected = number - 1 == ask["at"]
            out += [("class:ask.selected" if selected else "", f"  {'❯' if selected else ' '} {number}. {words}"),
                    ("", "\n")]
        tab, no = self.keymap.key("confirm:addNote"), self.keymap.key("confirm:no")
        if ask.get("request"):
            out.append(("class:status.hint", f"  {t('approval', 'enter')}" + (f" · {no} {ask['options'][ask['no']][1]}" if no else "")))
        elif ask["note"]:
            out.append(("class:status.hint", f"  {t('approval', 'note open', tab=tab)}"))
        else:
            out.append(("class:status.hint", "  " + " · ".join(part for part in (
                t("approval", "enter"), t("approval", "decline", no=no) if no else "", t("approval", "add note", tab=tab) if tab else "") if part)))
        return out

    def shortcuts(self) -> list:
        """The three columns of the ? panel and of /help, as Claude Code's shortcuts list is
        laid out: what starts an input, then `key to action` for every key that works here."""
        def row(action, words):
            key = self.keymap.key(action)
            return t("keys", "does", key=key, words=words) if key else None

        session = not self._identity_chat()
        newline = [key for key in self.keymap.of("chat:newline")]
        reported = terminal_setup.shift_enter()
        if reported != "native":
            newline = [key for key in newline if key != "shift+enter"]
        first = [row("chat:submit", t("keys", "send")), t("keys", "shell"), t("keys", "shell only"), t("keys", "commands"), t("keys", "files"),
                 row("autocomplete:accept", t("keys", "complete")), t("keys", "newline typed"), row("chat:cancel", t("keys", "stop")),
                 t("keys", "clear") if self.keymap.key("chat:cancel") == "esc" else None, row("app:interrupt", t("keys", "stop or leave"))]
        second = [row("chat:cycleMode", t("keys", "cycle")),
                  row("app:toggleTranscript", t("keys", "transcript")),
                  row("app:toggleTimeline", t("keys", "timeline")) if session else None,
                  (t("keys", "or").join(newline[:2]) + t("keys", "newline")) if newline else None,
                  "shift+enter: /terminal-setup" if reported == "setup" else None,
                  " ".join(filter(None, (self.keymap.key("history:previous"), self.keymap.key("history:next")))) + t("keys", "history"),
                  row("history:search", t("keys", "search")), row("chat:clearInput", t("keys", "redraw"))]
        third = [row("chat:undo", t("keys", "undo")), t("keys", "suspend") if sys.platform != "win32" else None,
                 row("chat:imagePaste", t("keys", "paste")), row("chat:modelPicker", t("keys", "model")),
                 row("chat:stash", t("keys", "stash")), row("chat:externalEditor", t("keys", "editor")),
                 row("app:exit", t("keys", "delete or leave")), t("keys", "readline"), t("keys", "customize")]
        return [[text for text in column if text] for column in (first, second, third)]

    def shortcut_rows(self, room: int) -> list:
        """The rows of the keys, in fewer columns where three have no room."""
        columns = self.shortcuts()
        every = [text for column in columns for text in column]
        for count in range(len(columns), 0, -1):
            widths = [max(map(formats.cells, column)) + 3 for column in columns]
            if sum(widths) - 3 <= room or count == 1:
                return ["".join(map(formats.fit, row, widths)).rstrip() for row in zip_longest(*columns, fillvalue="")]
            size = -(-len(every) // (count - 1))
            columns = [every[at:at + size] for at in range(0, len(every), size)]

    def _keys(self):
        return [("class:help", "\n".join(f"  {row}" for row in self.shortcut_rows(self._columns() - 3)))]

    @property
    def session(self):
        return getattr(self.conversation, "session", None)

    # The keys.

    def _bindings(self) -> KeyBindings:
        """The keymap as prompt_toolkit bindings. A context added later wins a key an earlier
        one binds too; a key no keymap names (the text editing keys) is bound here once."""
        bound, keymap, buffer = KeyBindings(), self.keymap, self.buffer
        fixed = {"ctrl+backspace"}
        keys.bound.clear()
        keys.bound.update(keymap.carried() | fixed)
        views.use(keymap)  # the lists and readers opened over the chat take the same keys
        for carrier in {*keys.carriers().values(), keys.carrier("ctrl+backspace")}:
            bound.add(carrier)(lambda event: None)  # a carrier nothing takes types nothing

        searching = Condition(lambda: self.search is not None)
        asking = Condition(lambda: self.ask is not None)
        choosing = Condition(lambda: self.ask is not None and not self.ask["note"])
        typing = ~searching & ~choosing
        empty = Condition(lambda: not buffer.text)
        clipboard = lambda event: event.app.clipboard  # noqa: E731

        # Editing that is no action of the keymap (Claude Code's "Text editing").
        @bound.add("escape", "b", filter=typing)
        @bound.add("escape", "left", filter=typing)
        @bound.add("c-left", filter=typing)
        def _(event):
            buffer.cursor_position = editing.word_start(buffer.text, buffer.cursor_position)

        @bound.add("escape", "f", filter=typing)
        @bound.add("escape", "right", filter=typing)
        @bound.add("c-right", filter=typing)
        def _(event):
            buffer.cursor_position = editing.word_end(buffer.text, buffer.cursor_position)

        @bound.add("escape", "d", filter=typing)
        def _(event):
            editing.kill(buffer, clipboard(event), buffer.cursor_position,
                         editing.word_end(buffer.text, buffer.cursor_position))

        @bound.add("escape", "backspace", filter=typing)
        @bound.add(keys.carrier("ctrl+backspace"), filter=typing)
        def _(event):
            editing.kill(buffer, clipboard(event), editing.word_start(buffer.text, buffer.cursor_position),
                         buffer.cursor_position)

        @bound.add("c-w", filter=typing)
        def _(event):
            before = buffer.document.text_before_cursor
            editing.kill(buffer, clipboard(event), len(before.rstrip()) - len(before.rstrip().split()[-1])
                         if before.strip() else 0, buffer.cursor_position)

        @bound.add("c-k", filter=typing)
        def _(event):
            end = buffer.document.get_end_of_line_position()
            editing.kill(buffer, clipboard(event), buffer.cursor_position,
                         buffer.cursor_position + (end or (1 if buffer.cursor_position < len(buffer.text) else 0)))

        @bound.add("c-u", filter=typing)
        def _(event):
            start = -buffer.document.get_start_of_line_position()
            editing.kill(buffer, clipboard(event), buffer.cursor_position - (start or (1 if buffer.cursor_position else 0)),
                         buffer.cursor_position)

        @bound.add("backspace", filter=typing)
        def _(event):
            editing.backspace(buffer)

        @bound.add("c-z")
        def _(event):
            if sys.platform != "win32":
                event.app.create_background_task(self._suspend())

        @bound.add(Keys.BracketedPaste, filter=typing)
        def _(event):
            buffer.insert_text(self.attachments.paste(event.data))

        @bound.add("?", filter=empty & typing & ~asking)
        def _(event):
            self.help = not self.help

        @bound.add(Keys.Any, filter=choosing)
        def _(event):
            pass  # the approval has the keys until it is answered

        for digit in "123456789":
            @bound.add(digit, filter=choosing)
            def _(event, digit=digit):
                if int(digit) <= len(self.ask["options"]):
                    self._answer(int(digit) - 1)

        # Searching the history: what is typed is the query.
        @bound.add(Keys.Any, filter=searching)
        @bound.add(Keys.BracketedPaste, filter=searching)
        def _(event):
            self._search_for(self.search["query"] + event.data.replace("\r", " ").replace("\n", " "))

        @bound.add("backspace", filter=searching)
        def _(event):
            if self.search["query"]:
                self._search_for(self.search["query"][:-1])
            else:
                self._search_end(restore=True)

        for moving in ("left", "right", "up", "down", "home", "end", "c-a", "c-e", "c-k", "c-u", "c-w", "delete"):
            @bound.add(moving, filter=searching)
            def _(event):
                self._search_end()
                event.key_processor.feed(event.key_sequence[-1], first=True)

        run = lambda name: self.submit("/" + name)  # noqa: E731
        keymap.bind(bound, "Global", {
            "app:interrupt": lambda event: self._interrupt_key(event),
            "app:exit": lambda event: self._exit_key(event),
            "app:redraw": lambda event: self._redraw(),
            "app:toggleTranscript": lambda event: self.do_transcript(""),
            "app:toggleTimeline": lambda event: self.run_command("timeline")})
        keymap.bind(bound, "Chat", {
            "chat:cancel": lambda event: self._cancel(event),
            "chat:clearInput": lambda event: self._redraw(),
            "chat:cycleMode": lambda event: self._cycle_level(),
            "chat:modelPicker": lambda event: self.do_model(""),
            "chat:submit": lambda event: self._enter(event),
            "chat:newline": lambda event: buffer.newline(copy_margin=False),
            "chat:undo": lambda event: self._undo(),
            "chat:externalEditor": lambda event: event.app.create_background_task(self._guarded(self._edit_draft)),
            "chat:stash": lambda event: self._stash(),
            "chat:imagePaste": lambda event: self._paste_image(),
            "history:search": lambda event: self._search_start(),
            "history:previous": lambda event: self._up(),
            "history:next": lambda event: self._down()},
            filter=typing, command=run, filters={"chat:cancel": typing & ~vi_insert_mode})
        keymap.bind(bound, "Help", {"help:dismiss": lambda event: setattr(self, "help", False)},
                    filter=typing & Condition(lambda: self.help) & ~vi_insert_mode)
        keymap.bind(bound, "Autocomplete", {
            "autocomplete:accept": lambda event: self._complete(),
            "autocomplete:dismiss": lambda event: buffer.cancel_completion(),
            "autocomplete:previous": lambda event: buffer.complete_previous(),
            "autocomplete:next": lambda event: buffer.complete_next()}, filter=typing & has_completions)
        keymap.bind(bound, "Confirmation", {
            "confirm:yes": lambda event: self._answer(self.ask["at"]),
            "confirm:no": lambda event: self._decline(),
            "confirm:previous": lambda event: self._choose(-1),
            "confirm:next": lambda event: self._choose(1),
            "confirm:addNote": lambda event: self._note_field()}, filter=asking)
        keymap.bind(bound, "HistorySearch", {
            "historySearch:next": lambda event: self._search_for(self.search["query"], self.search["skip"] + 1),
            "historySearch:accept": lambda event: self._search_end(),
            "historySearch:cancel": lambda event: self._search_end(restore=True),
            "historySearch:execute": lambda event: self._search_end(send=True)}, filter=searching)
        return bound

    def _twice(self, key) -> bool:
        """Whether `key` was pressed within TWICE seconds before (then it no longer counts)."""
        now, before = time.time(), self.armed.get(key)
        self.armed[key] = None if before and now - before < TWICE else now
        return bool(before and now - before < TWICE)

    def _interrupt_key(self, event):
        """Ctrl+C: stop what runs; then clear the input (the draft comes back with Up); the
        second press within TWICE leaves, also while the agent works (it goes on)."""
        if self._twice("c-c"):
            event.app.exit()
            return
        if self._busy() and self.conversation is not None and not self.interrupted:
            self.interrupt()
        elif self.buffer.text:
            self._clear_draft()
        self.armed["leave"] = ("Ctrl-C", time.time())

    def _exit_key(self, event):
        """Ctrl+D: with text, delete the character after the cursor; on an empty input the
        second press within TWICE leaves."""
        if self.buffer.text:
            self.buffer.delete(1)
        elif self._twice("c-d"):
            event.app.exit()
        else:
            self.armed["leave"] = ("Ctrl-D", time.time())

    def _cancel(self, event):
        """Esc: stop waiting for the host, else stop the turn; twice with text: clear the input."""
        if self.waiting is not None:
            self.waiting.cancel()
        elif self._busy() and self.conversation is not None:
            self.interrupt()
        elif self.buffer.text and self._twice("escape"):
            self._clear_draft()

    def _clear_draft(self):
        """Empty the input, keeping what was in it for Up."""
        self.history.draft(self.buffer.text, self.attachments.kept(self.buffer.text))
        self.buffer.set_document(Document(""))

    def _put(self, text: str, kept=None):
        """`text` into the input with the cursor at its end (a recalled message, a draft given back)."""
        if kept:
            self.attachments.restore(kept)
        self.buffer.set_document(Document(text, len(text)))

    def _up(self):
        """Up: a row up in the draft; from its first row, the message before in the history."""
        if editing.vertical(self.buffer, self._columns() - 2, -1):
            return
        entry = self.history.previous(self.buffer.text)
        if entry is not None:
            self._put(entry["text"], entry)

    def _down(self):
        if editing.vertical(self.buffer, self._columns() - 2, 1):
            return
        entry = self.history.next()
        if entry is not None:
            self._put(entry["text"], entry)

    def _enter(self, event):
        buffer = self.buffer
        state = buffer.complete_state
        slash = buffer.text.startswith("/") and " " not in buffer.text
        typed = find(buffer.text[1:]) if slash else None
        if typed is not None and self.available(typed[0]) is not None:
            slash = False  # a command that this conversation has not is answered so: /mode is not taken for /model
        if state and state.completions and (state.current_completion or slash):
            # A completion picked (or the command the letters name): taken; Enter sends once nothing changes.
            picked = state.current_completion or state.completions[0]
            if _nothing(picked):
                buffer.cancel_completion()  # nothing matches: sent as typed, answered "Unknown command"
            else:
                before = buffer.text
                buffer.apply_completion(picked)
                found = find(buffer.text[1:]) if slash else None
                if found is not None and found[1].words and not found[1].words.startswith("["):
                    buffer.insert_text(" ")
                    return
                if not slash and buffer.text != before:
                    return
        if buffer.document.text_before_cursor.endswith("\\"):
            buffer.delete_before_cursor()
            buffer.newline(copy_margin=False)
            return
        self._send_draft()

    def _send_draft(self):
        text = self.buffer.text
        self.history.add(text, self.attachments.kept(text))
        self.buffer.set_document(Document(""))
        self.help = False
        self.submit(text)
        if self.stash is not None and not self.buffer.text:
            self._stash()  # what was put aside comes back once something was sent

    def _complete(self):
        """Tab on the list: the highlighted suggestion, or the first."""
        state = self.buffer.complete_state
        if state and state.completions:
            picked = state.current_completion or state.completions[0]
            if not _nothing(picked):
                self.buffer.apply_completion(picked)

    def _undo(self):
        """Ctrl+_: the last edit undone. What was typed goes a word at a time (prompt_toolkit
        keeps a step for every character typed)."""
        buffer, steps = self.buffer, 0
        while True:
            before = buffer.text
            buffer.undo()
            after = buffer.text
            if after == before or len(before) - len(after) != 1:
                return
            at = next((index for index in range(len(after)) if before[index] != after[index]), len(after))
            if before[at].isspace():
                if steps:
                    buffer.redo()  # the space before the word stays
                return
            steps += 1

    def _stash(self):
        """Ctrl+S: put the draft aside; on an empty input, bring it back."""
        buffer = self.buffer
        if buffer.text:
            self.stash = (buffer.text, buffer.cursor_position, self.attachments.kept(buffer.text))
            buffer.set_document(Document(""))
        elif self.stash is not None:
            (text, cursor, kept), self.stash = self.stash, None
            self.attachments.restore(kept)
            buffer.set_document(Document(text, cursor))

    async def _edit_draft(self):
        """Ctrl+G: the draft in the user's editor; what is saved there is the draft."""
        folder = data() / "drafts"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"draft-{os.getpid()}.md"
        path.write_text(self.buffer.text, encoding="utf-8", newline="\n")
        try:
            await self._edit(path, say=False)
            self._put(path.read_text(encoding="utf-8").rstrip("\n"))
        finally:
            path.unlink(missing_ok=True)

    def _paste_image(self):
        """The image on the clipboard as a chip in the draft; its file goes with the message."""
        from . import clipboard

        generation = self.generation

        def read():
            found = clipboard.image(data() / "pasted", time.strftime("image-%Y%m%d-%H%M%S"))
            if generation != self.generation:
                return
            if found is None:
                self.note(t("conversation", "no image"), "yellow")
            else:
                self._later(lambda: generation == self.generation and self.buffer.insert_text(self.attachments.image(found)))

        self._background(read)

    async def _suspend(self):
        """Ctrl+Z: back to the shell until `fg` (not on Windows)."""
        import signal

        self._report_keys(False)
        async with in_terminal():
            os.kill(0, signal.SIGTSTP)
        self._report_keys(True)

    # The history search (Ctrl+R).

    def _search_start(self):
        self.search = {"query": "", "skip": 0, "failed": False,
                       "original": (self.buffer.text, self.buffer.cursor_position)}
        self.buffer.cancel_completion()

    def _search_for(self, query: str, skip: int = 0):
        search = self.search
        entry = self.history.search(query, skip)
        if entry is None and skip:
            return  # no earlier match: the one shown stays
        search.update(query=query, skip=skip, failed=bool(query) and entry is None, entry=entry)
        if entry is not None:
            self._put(entry["text"], entry)
        elif not query:
            self.buffer.set_document(Document(*search["original"]))
        self.buffer.cancel_completion()

    def _search_end(self, restore=False, send=False):
        search, self.search = self.search, None
        if restore:
            self.buffer.set_document(Document(*search["original"]))
        elif send and self.buffer.text.strip():
            self._send_draft()

    # The approval level and the settings the chat reads.

    def settings_values(self) -> dict:
        """Read global settings via /api/app/settings when host is connected, else local config.toml."""
        from ..settings import Settings

        host = getattr(self.conversation, "host", None) or getattr(self, "host", None)
        if host is not None:
            try:
                remote = host.get("/api/app/settings")
                if isinstance(remote, dict) and isinstance(remote.get("values"), dict):
                    return remote["values"]
            except Exception:  # noqa: BLE001
                pass
        try:
            return Settings(data()).get()
        except (OSError, ValueError):
            return {}

    def language(self) -> str:
        """The language that is spoken here ('zh' or 'en'), for what a package says."""
        return spoken()

    def _read_settings(self):
        """What settings say of the chat (via /api/app/settings when host is connected, else config.toml)."""
        from . import settings as tui_settings

        values = self.settings_values()
        speak(tui_settings.lang_of(values))
        if not values:
            return
        approvals = values.get("approvals") or {}
        self.level = approvals.get("programs", self.level)
        self.exec_mode = approvals.get("mode", self.exec_mode)
        self.vim = (values.get("terminal") or {}).get("editor_mode") == "vim"
        thinking = (values.get("general") or {}).get("thinking")
        self.thinking_mode = thinking if thinking in ("collapsed", "expanded", "hidden") else "collapsed"
        app = self.__dict__.get("app")
        if app is not None:
            app.editing_mode = EditingMode.VI if self.vim else EditingMode.EMACS

    def _cycle_level(self):
        """Shift+Tab: the next approval level (approvals.programs); in the conversation with an identity, whether it executes commands without asking:
        that it asks holds at once, and that it does not is confirmed."""
        if self._identity_chat():
            rule = self._rule()
            if rule is None:
                return
            if requests.allowed(rule):
                self._decide(rule, requests.WITHDRAW, {"program": requests.EXECUTE})
            else:
                self._ask_always(rule)
            return
        level = LEVELS[(LEVELS.index(self.level) + 1) % len(LEVELS)] if self.level in LEVELS else LEVELS[0]
        try:
            self._update_settings({"approvals": {"programs": level}})
        except Exception as error:  # noqa: BLE001
            self.problem(error)
            return
        self.level = level
        self.stamps = (self.stamps[0], _stamp(data() / "config.toml"))
        self.app.invalidate()

    def _update_settings(self, patch: dict) -> None:
        """Persist global settings via Host API /api/app/settings when available, else local Settings."""
        from ..settings import Settings

        host = getattr(self.conversation, "host", None) or getattr(self, "host", None)
        if host is not None:
            try:
                host.post("/api/app/settings", patch)
                return
            except Exception:  # noqa: BLE001 - fall back to local store when host lacks route
                pass
        Settings(data()).update(patch)

    async def _watch(self):
        """Take the keybindings file and the settings again when they change on disk."""
        while True:
            await asyncio.sleep(1.0)
            stamps = (keymaps.stamp(data()), _stamp(data() / "config.toml"))
            if stamps[0] != self.stamps[0]:
                self.reload_keys()
            if stamps[1] != self.stamps[1]:
                self._read_settings()
            self.stamps = stamps

    def reload_keys(self):
        """Read keybindings.json again and bind what it says; say what is wrong with it."""
        self.keymap = keymaps.load(data())
        self.bound = self._bindings()
        for problem in self.keymap.problems:
            self.note(f"{keymaps.FILE}: {problem}", "yellow")
        self.app.invalidate()

    def _report_keys(self, on: bool):
        """Ask the terminal to report modified keys (keys.ENABLE), or put it back as it was."""
        translator = getattr(getattr(self.app, "input", None), "translator", None)
        if translator is None:
            return  # the console's key records carry every modifier: nothing to ask for
        output = self.app.output
        if on:
            translator.on_kitty = lambda: (output.write_raw(keys.KITTY_ON), output.flush())
            output.write_raw(keys.ENABLE + (keys.KITTY_ON if translator.kitty else ""))
        else:
            translator.on_kitty = None
            output.write_raw((keys.KITTY_OFF if translator.kitty else "") + keys.MODIFY_OFF)
        output.flush()

    async def _view(self, coroutine):
        """A full-screen view over the chat; what it returns."""
        size = self.app.output.get_size()
        try:
            async with in_terminal(render_cli_done=False):
                return await coroutine
        finally:
            if sys.platform != "win32" and self.app.output.get_size() != size:
                self._resized()

    def update_settings(self, patch: dict) -> None:
        """Persist global settings via the session host or local config.toml (for package commands)."""
        self._update_settings(patch)

    async def choose(self, title: str, rows: list[str], *, current: int = 0, hint: str = ""):
        """Show a full-screen choice picker over the chat (for package commands)."""
        return await self._view(views.choose(title, rows, current=current, hint=hint))

    async def full_screen(self, fn, *args, **kwargs):
        """Suspend prompt_toolkit to run a blocking full-screen TTY callable cleanly."""
        if hasattr(self, "_report_keys"):
            self._report_keys(False)
        try:
            async with in_terminal(render_cli_done=False):
                return await asyncio.to_thread(fn, *args, **kwargs)
        finally:
            if hasattr(self, "_report_keys"):
                self._report_keys(True)
            if sys.platform != "win32" and hasattr(self, "_resized"):
                self._resized(force=True)

    def run(self):
        """Until the user leaves; returns the conversation shown then (None: none)."""
        # The views opened over the chat read the same keys as the chat: the session's input is
        # the chat's while it runs (prompt_toolkit 3.0.52 keeps it in AppSession._input; a
        # session of its own would hide the running chat from patch_stdout's thread).
        session = get_app_session()
        before, session._input = session._input, self.app.input
        if not (type(self.app.output).__name__.startswith("Dummy") or type(self.app.input).__name__.startswith("Dummy")):
            extensions.tui_start(self)
        self._banner()
        self.printed_size = self.app.output.get_size()
        try:
            with patch_stdout(raw=True):
                self.app.run(pre_run=self._begin)
        finally:
            session._input = before
            self._report_keys(False)
        self.stop.set()
        self._farewell()
        return self.conversation

    def _begin(self):
        # prompt_toolkit calls pre_run before it puts the terminal in raw mode: a query sent now
        # would have its answer echoed by the terminal (`^[[?1;2;4c` on the screen). Ask once the
        # application runs, in raw mode, where the answer is read as input.
        async def ask():
            self._report_keys(True)

        self.app.create_background_task(ask())
        self.app.create_background_task(self._watch())
        for problem in self.keymap.problems:
            self.note(f"{keymaps.FILE}: {problem}", "yellow")
        if self.conversation is not None:
            self._follow(self.conversation, self.records)
        else:
            self._open()

    def _farewell(self):
        """What leaving says: the agent goes on, how to come back, how to stop it."""
        conversation = self.conversation
        if isinstance(conversation, life.AgentChat) and self.host is not None:
            name = (self.identity or {}).get("name") or t("leave", "the agent")
            lines = [t("leave", "agent goes on", name=name), t("leave", "agent back"),
                     t("leave", "agent stop")]
        elif conversation is not None and self.status not in (*ENDED, LOST, None) and self.host is not None:
            lines = [t("leave", "goes on"), t("leave", "back"),
                     t("leave", "stop")]
        else:
            return
        for line in lines:
            self.console.print(Text(line, style="dim"))

    def _agent_mode(self) -> bool:
        """Whether the chat is an identity's (an identity, and nothing on the command line that
        names a conversation of the app's agent: --workspace, --folder, --agent)."""
        return (bool(getattr(self, "identity", None)) and not getattr(getattr(self, "start", None), "named", False)
                and not getattr(self, "identity_chat_error", None))

    def _identity_chat(self) -> bool:
        """Whether what is open is a conversation of the identity, or will be: no session."""
        return isinstance(self.conversation, life.AgentChat) or self.conversation is None and self._agent_mode()

    def _open(self):
        if not self._agent_mode():
            self._open_environment()
            self._first_message()
            return
        generation = self.generation
        self.before_start, self.status, self.starting = None, "starting", t("start", "connecting")

        def connect():
            try:
                from ..host import Host

                host = self.host or Host.connect(log=lambda message: self._later(self._starting, message, generation))
                self._later(self._left_out, host)
                # The conversation harness was started on (harness -r CHAT), else the main one.
                chat = life.AgentChat(host, self.identity, getattr(self.start, "chat", None) or life.MAIN)
                chat.describe()
            except Exception as error:
                self._later(self._agent_unavailable, generation, error)
                return
            self._later(self._agent_opened, generation, host, chat)

        threading.Thread(target=connect, daemon=True).start()

    def _left_out(self, host) -> None:
        """Say once which packages this host left out and why (its `problems`): what they
        would add is missing from this chat, and the reason is not in a log only."""
        shown = self.__dict__.setdefault("_problems_shown", set())
        for text in ((getattr(host, "state", None) or {}).get("problems") or {}).values():
            if text not in shown:
                shown.add(text)
                self.note(text, "yellow")

    def _agent_opened(self, generation, host, chat):
        if generation != self.generation:
            return
        self.host, self.starting = host, None
        self._follow(chat)
        self._first_message()

    def _first_message(self):
        """The message harness was started with (harness "do this") is sent once the chat is open."""
        prompt = getattr(self.start, "prompt", None)
        if prompt:
            self.start.prompt = None
            self.send(prompt)

    def _agent_unavailable(self, generation, error):
        if generation != self.generation:
            return
        self.status, self.starting = None, None
        self.identity_chat_error = str(error)
        self.problem(error, t("conversation", "agent unavailable"))
        if isinstance(error, RemoteError):
            self._open_environment()  # the host answers: ask it where the conversation works

    def _agent_show(self, record):
        """A record of the identity's conversation (or a notice about another one of it)."""
        kind = record.get("event")
        if kind == "live_now":
            self.live = record["live"]
        elif kind == "waiting_now":
            self.unsent = record["waiting"]
        elif kind == "requests_now":
            self._requests_now(record["requests"], record["elsewhere"])
        elif kind == "meta_now":
            self._sync_agent_meta(record["meta"])
        elif kind == "agent_state":
            self.interrupted = record["stopping"]
            self._state(record["status"])
        else:
            if kind != "notice":
                self._keep(record)
            if kind == "reply":
                self.answers.append(str(record.get("text") or ""))
            if kind != "user" or record.get("history") or not self._pop_echo(record.get("text")):
                self._print(*[part for text, style in life.lines(record)
                              for part in ((Answer(style), Text("")) if text == "answer" else (Line(text, style=style),))])
        self.app.invalidate()

    def _echo_queue(self) -> list:
        cur = getattr(self, "echoed", None)
        if isinstance(cur, list):
            return cur
        self.echoed = [] if cur is None else [cur]
        return self.echoed

    def _push_echo(self, text) -> None:
        self._echo_queue().append(text)

    def _pop_echo(self, text) -> bool:
        queue = self._echo_queue()
        if queue and queue[0] == text:
            queue.pop(0)
            return True
        if text in queue:
            queue.remove(text)
            return True
        return False

    def _drop_echo(self, text) -> None:
        queue = self._echo_queue()
        for idx in range(len(queue) - 1, -1, -1):
            if queue[idx] == text:
                queue.pop(idx)
                return

    def _state(self, status):
        """The conversation's status; a turn that begins is timed from now."""
        if status == "RUNNING" and self.status != "RUNNING":
            self.since = time.time()
        self.status = status

    def _keep(self, record):
        self.seen.append(record)
        if len(self.seen) > KEPT:
            del self.seen[:len(self.seen) - KEPT]

    def _sync_agent_meta(self, meta) -> None:
        """Reflect AgentChat metadata (model, effort, model_options) in chat status state."""
        if not isinstance(meta, dict):
            return
        if "model" in meta:
            model_id = meta.get("model")
            self.model_entry = model_id
            if model_id:
                label = str(model_id)
                try:
                    from ..model_list import select
                    from ..onboarding import model_name

                    row = None
                    host_rows = self._model_catalog(prefer_host=True, fallback=False)
                    if host_rows:
                        row = next((r for r in host_rows if r.get("id") == str(model_id)), None)
                    if row is None:
                        row = select(data(), str(model_id), native=True)
                    if row is not None:
                        label = model_name(row)
                except (OSError, ValueError):
                    pass
                self.model = label
            else:
                self._refresh_next_model()
        if "effort" in meta:
            self.model_effort = meta.get("effort") or None
        if "model_options" in meta:
            opts = meta.get("model_options")
            self.model_options = dict(opts) if isinstance(opts, dict) and opts else None

    def _restore_draft(self, text: str, kept=None):
        """Put a failed draft and its attachment chips back ahead of any newly typed input."""
        if not text:
            return
        current = self.buffer.text
        if current:
            combined = f"{text}\n{current}"
            merged = self.attachments.kept(current)
            if kept:
                pastes = {**(kept.get("pastes") or {}), **(merged.get("pastes") or {})}
                images = {**(kept.get("images") or {}), **(merged.get("images") or {})}
                merged = {**({"pastes": pastes} if pastes else {}), **({"images": images} if images else {})}
            self._put(combined, merged or None)
        else:
            self._put(text, kept)
        self.note(t("conversation", "back in the box"))

    def _client(self):
        """The identity's /api/agent routes on the host; None (and a note) without an identity."""
        if not getattr(self, "identity", None):
            self.note(t("conversation", "only an agent"), "yellow")
            return None
        return life.Client(self._host(), self.identity["id"])

    def _banner(self):
        """Above the input when the chat opens, as Claude Code starts: the product and its
        version, the model and who it runs as, the directory."""
        from .. import __version__

        here = os.getcwd().replace(os.path.expanduser("~"), "~", 1)
        identity = getattr(self, "identity", None)
        who = [part for part in (self.model, t("conversation", "as", name=identity['name']) if identity else None) if part]
        self._print(Text.assemble(("▌ ", "#af87ff"), ("The Harness", "bold"), (f" v{__version__}", "dim")),
                    Text.assemble(("▌ ", "#af87ff"), (" · ".join(who) or t("conversation", "no model"), "dim")),
                    Text.assemble(("▌ ", "#af87ff"), (here, "dim")), Text(""))
        if warning := getattr(self.start, "warning", None):
            self.note(warning, "yellow")
        from ..update import check_in_background

        # A newer release on PyPI, in one line (asked at most once a day, in the background).
        check_in_background(self.note)

    # Printing into the scrollback (patch_stdout carries it above the live region).

    def _print(self, *renderables):
        self.printed.extend(renderables)
        try:
            self.console.width = self.app.output.get_size().columns
        except Exception:
            pass
        for renderable in renderables:
            self.console.print(renderable)

    def _resized(self, force=False):
        """The terminal changed size: clear it and print the chat again at the new width, then
        draw the live region, as Claude Code does. A terminal reflows the rows it already shows
        in its own way (tmux 3.2 and 3.8 split the same row differently), so erasing the old
        live region in place left some of its rows behind. Clearing also takes the terminal's
        scrollback from before the chat started."""
        app = self.app
        size = app.output.get_size()
        if size == self.printed_size and not force:
            return
        self.printed_size = size
        stream = io.StringIO()
        again = console(self.console.color_system, file=stream, width=size.columns)
        for renderable in self.printed:
            again.print(renderable)
        # Home, clear the screen, then the scrollback (clearing the screen copies it there in tmux).
        app.output.write_raw("\x1b[H\x1b[2J\x1b[3J" + stream.getvalue().replace("\n", "\r\n"))
        app.output.flush()
        app.renderer.reset(leave_alternate_screen=False)
        app.renderer.request_absolute_cursor_position()
        app.invalidate()

    def _between(self, title: str) -> None:
        """The line between two conversations."""
        self._print(Text(f"── {title} " + "─" * 40, style="dim"))

    def _redraw(self):
        """Ctrl+L: draw the whole terminal again, keeping the input and the conversation."""
        self._resized(force=True)

    def note(self, text, style="dim"):
        self._later(self._print, Line(str(text), style=style))

    def problem(self, error, lead: str = "") -> None:
        """A failure as every frontend says it (problems.py): what went wrong, in red, then
        what to do and where the log is. `error` is an exception or its words."""
        first, *rest = problem_lines(error if isinstance(error, BaseException) else Problem(str(error)))
        if str(getattr(error, "code", "")).startswith(("host_", "data_")):
            lead = ""  # the reason names the session host already
        self.note(f"{lead}{first}", "red")
        for line in rest:
            self.note(f"  {line}")

    def _later(self, function, *args):
        """`function` on the chat's own thread (the event loop), from any thread."""
        loop = getattr(self.app, "loop", None)
        if loop is not None and self.app.is_running:
            loop.call_soon_threadsafe(function, *args)
        else:
            function(*args)

    def _background(self, function, *args):
        """`function` on a thread of its own (the host's calls block); an error is noted
        only if this chat has not switched since it was started."""
        generation = self.generation

        def run():
            try:
                function(*args)
            except Exception as error:
                if generation == self.generation:
                    self.problem(error)

        threading.Thread(target=run, daemon=True).start()

    # The conversation's records.

    def _reset(self):
        self.names, self.program, self.last_program, self.programs, self.said = {}, None, None, 0, None

    def _follow(self, conversation, records=None):
        """Show `conversation` from its first record (or `records`, a local one's), in place of
        any other (that goes on)."""
        self.stop.set()
        self.stop, self.generation = threading.Event(), self.generation + 1
        self.pending = []
        self.starting = None
        self.conversation, self.lanes = conversation, Lanes()
        self._asked(None)
        self.learning, self.workspace, self.parked = None, None, False
        self.live, self.unsent, self.since = None, [], None
        self.requests, self.elsewhere, self.put_off, self.answering = [], 0, set(), set()
        self._transcript_records = None
        self.seen, self.answers, self.interrupted, self.unread = [], [], False, False
        if isinstance(conversation, life.AgentChat):
            self.skills = []
        self.instruction_files = []  # (label, path) of each instruction file the conversation read
        self.status = getattr(conversation, "status", None)
        self._reset()
        generation, stop = self.generation, self.stop
        if records is None:
            records = conversation.records(stop=stop) if isinstance(conversation, life.AgentChat) else _records(conversation, self.host, stop)

        def read():
            try:
                if hasattr(conversation, "describe"):
                    conversation.describe()
                    agent = conversation.agent or {}
                    self._later(self._described, generation, agent)
            except Exception:
                pass
            for record in records:
                if generation != self.generation:
                    return
                self._later(self._came, record, generation)

        threading.Thread(target=read, daemon=True).start()

    def _described(self, generation, agent):
        if generation == self.generation:
            self.model, self.workspace = agent.get("model") or self.model, agent.get("workspace")

    def _came(self, record: dict, generation):
        """What the conversation shown gave: a record, that its host does not answer or does again, or that something in it cannot be read, which is said once and left."""
        if generation != self.generation:
            return
        if record.get("event") == "connection":
            return self._connection(record["error"], record.get("host"))
        error = record.get("error") if record.get("event") == "unread" else None
        if error is None:
            try:
                self.show(record)
            except Exception as unread:  # noqa: BLE001 - the next one is shown
                error = unread
        if error is None:
            self.unread = False
        elif not self.unread:
            self.unread = True
            said = t("conversation", "unreadable")
            if isinstance(error, Problem):
                self.problem(error, t("line", "about", what=said, said=""))
            else:
                self.note(said, "red")

    def _connection(self, error, host=None):
        """The host does not answer (`error`): nothing is shown as working until it does again."""
        self.host = host
        if error is not None:
            self.note(t("conversation", "lost"), "yellow")
            if self.status not in ENDED:
                self.status, self.interrupted = LOST, False
        else:
            self.note(t("conversation", "found again"))
            self.status = self.conversation.status
        self.app.invalidate()

    def show(self, record: dict):
        if record.get("agent_chat") is not None:
            self._agent_show(record)
            return
        self._keep(record)
        self.lanes.add(record)
        kind = record.get("event")
        if kind in ("workspace_reclaimed", "resumed"):
            self.parked = kind == "workspace_reclaimed"
        if kind == "state":
            self._state(record["status"])
            self.interrupted = False
            if self.status in ("IDLE", "PAUSED", *ENDED):
                self._asked(None)
        if kind in ("physical_answer", "confirmation"):
            self._asked(None)
        if kind == "instructions":
            known = getattr(self, "instruction_files", None)
            if known is None:
                known = self.instruction_files = []
            known += [(item["label"], item["path"]) for item in record.get("files") or ()
                      if (item["label"], item["path"]) not in known]
        # The timeline's items too, for the reasoning and the answer of finish() in a program.
        thinking = getattr(self, "thinking_mode", "collapsed") != "hidden"
        items = [item for item in transcript.items(record, self.names, timeline=True, thinking=thinking)
                 if item["kind"] not in TIMELINE]
        if kind == "cell" and self.program is not None:
            out = self._ended(record, items)
        else:
            out = [line for item in items for line in self._item(item, record)]
        if kind == "confirmation_request" and self.program is not None:
            # What it asks to run.
            out += self._program_lines(self.program)
        if kind in ("physical_request", "confirmation_request"):
            self._ask(record, items)
        if kind in ("library", "cell", "state") and self.host is not None:
            self._background(self._learning_now, self.conversation, self.generation)
        self._print(*out)
        self.app.invalidate()

    # An approval.

    def _ask(self, record, items):
        asked = next(item for item in items if item["kind"] in ("physical_request", "approval_request"))
        keys_ = asked.get("keys") or {}
        what = asked["text"] if asked["kind"] == "physical_request" else asked["text"].capitalize()
        why = keys_.get("why") if not keys_.get("sensitive") else None
        self._asked({"what": what, "why": t("approval", "why it asks", why=why) if why else t("approval", "waits"),
                     "options": transcript.approval_options(asked), "request_id": record.get("id")})

    def _asked(self, ask):
        """An approval begins to wait (the draft is put aside until it is answered), or stops waiting."""
        buffer = self.__dict__.get("buffer")
        before = self.ask
        if before is not None and buffer is not None and (ask is None or before.get("draft") is not None):
            draft = before.get("draft")
            if ask is None and draft is not None:
                buffer.set_document(Document(*draft))
            elif ask is None and before.get("note"):
                buffer.set_document(Document(""))
        if ask is None:
            self.ask = None
            return
        draft = (before or {}).get("draft")
        if before is None and buffer is not None and buffer.text:
            draft = (buffer.text, buffer.cursor_position)
            buffer.set_document(Document(""))
        no = next((at for at, (value, _) in enumerate(ask["options"]) if value is None), None)
        self.ask = {"why": "", "at": 0, "no": no, **ask, "note": False, "draft": draft}

    # What the identity requests: a command waits for the person's consent.

    def _requests_now(self, waits: list, elsewhere: int):
        if elsewhere > self.elsewhere:
            self.note(t("approval", "elsewhere now", count=elsewhere))
        self.requests, self.elsewhere = waits, elsewhere
        now = {requests.key(one) for one in waits}
        self.put_off &= now
        self.answering &= now
        asked = (self.ask or {}).get("request") or {}
        if "number" in asked and requests.key(asked) not in map(requests.key, requests.unanswered(self.conversation.consent)):
            self._asked(None)  # it was answered somewhere else
        self._next_request()

    def _rule(self) -> dict | None:
        """Whether the identity executes commands without asking where this conversation is: in its work directory, or in the workspace whose window it is."""
        conversation = self.conversation
        if not isinstance(conversation, life.AgentChat) or conversation.read_only:
            return None
        return next((one for one in requests.rules(conversation.consent) if one["object"] == (conversation.about or requests.TERMINAL)), None)

    def _next_request(self):
        """Ask for the earliest that waits. Not while something is typed: the keys that write a message must not answer a request."""
        if self.ask is not None or self.buffer.text:
            return
        one = next((one for one in self.requests if requests.key(one) not in self.put_off | self.answering), None)
        if one is not None:
            self._ask_request(one)

    def _ask_request(self, one: dict):
        """The box for a request. It begins on Later, so that an Enter pressed for something else allows nothing; Esc refuses."""
        rule = requests.rule_of(getattr(self.conversation, "consent", None) or {}, one)
        text, size = requests.command_text(one), self.app.output.get_size()
        shown, room = editing.rows(text, max(10, size.columns - 2)), max(3, size.rows - 16)
        if len(shown) > room:  # the whole of it is above the box
            self._print(Text(text))
            text = t("approval", "more above", text=text[:shown[room - 2][1]], count=len(shown) - room + 1)
        options = [(requests.ONCE, called("answer", requests.ONCE)), *([(requests.ALWAYS, called("answer", requests.ALLOW))] if rule == "nobody" else []),
                   (requests.REFUSE, called("answer", requests.REFUSE)), (requests.LATER, t("approval", "later"))]
        about = requests.about(one, self.identity["name"], getattr(self.conversation, "consent", None))
        why = "\n  ".join(filter(None, (about, requests.cost(one))))
        if "options" in one:
            options = [*(((requests.CHOOSE, row["optionId"]), requests.exact(row["name"])) for row in one["options"]), (requests.LATER, t("approval", "later"))]
            why = about
        later, refuse = len(options) - 1, requests.plain(one, False)
        self._asked({"what": text, "why": why, "options": options, "request": one, "at": later,
                     "no": next((at for at, (kind, _) in enumerate(options) if kind == refuse), later)})

    def _ask_always(self, one: dict):
        """The box that confirms that something is always allowed; `one` is the request it is from, or only has the `object` and `where`."""
        self._asked({"what": f"{requests.always_text(one)} · {requests.name_of(one['object'], getattr(self.conversation, 'consent', None))}", "why": requests.cost(one, True),
                     "options": [(requests.ALLOW, called("answer", requests.ALLOW)), (requests.BACK, t("approval", "back"))], "request": one, "at": 1, "no": 1})

    def _answer_request(self, one: dict, kind):
        """Answer what is requested with one of the options of its box."""
        if kind == requests.ALWAYS:
            return self._ask_always(one)
        if kind == requests.BACK and "number" in one:
            return self._ask_request(one)
        self._asked(None)
        if kind == requests.LATER:
            self.put_off.add(requests.key(one))
        elif kind == requests.ALLOW:
            if "number" in one:  # it is allowed with it
                self.answering.add(requests.key(one))
            self._decide(one, kind, {"program": one.get("program", requests.EXECUTE)} | ({"request": one["number"]} if "number" in one else {}))
        elif kind != requests.BACK:
            self.answering.add(requests.key(one))
            kind, content = (kind[0], {"option": kind[1]}) if isinstance(kind, tuple) else (kind, {})
            self._decide(one, kind, {"request": one["number"]} | content)
        self._next_request()

    def _answer_by_command(self, allow: bool, words: str):
        """/approve and /deny in the conversation with an identity: for what waits here, the one that is picked when there are several. What was not
        shown in its box yet is shown there first."""
        if words and not (allow and words.lower() == "always"):
            self.note(t("approval", "usage") if allow else t("approval", "no reason"), "red")
            return
        waits = [one for one in self.requests if requests.key(one) not in self.answering]
        found = getattr(self.conversation, "consent", None) or {}

        def answer(one):
            kind = requests.plain(one, allow)
            if words and kind == requests.ONCE and requests.rule_of(found, one) == "nobody":
                kind = requests.ALWAYS
            if kind is None or requests.key(one) not in self.put_off:
                self._ask_request(one)
            else:
                self._answer_request(one, kind)

        async def pick():
            title = called("answer", requests.ONCE if allow and not words else requests.ALLOW if allow else requests.REFUSE)
            picked = await self._view(views.choose(title, [requests.line(one, found) for one in waits], hint=t("approval", "pick")))
            if picked is not None and waits[picked] in self.requests:
                answer(waits[picked])

        if not waits:
            self.note(t("approval", "nothing") + (t("approval", "elsewhere", elsewhere=self.elsewhere) if self.elsewhere else ""))
        elif len(waits) == 1:
            answer(waits[0])
        else:
            self.app.create_background_task(self._guarded(pick))

    def _decide(self, one: dict, kind: str, content: dict):
        conversation, generation = self.conversation, self.generation

        def run():
            try:
                answer = conversation.decide(one["object"], kind, content)
            except Exception:
                self._later(self._decided, generation, one, kind, None)
                raise
            self._later(self._decided, generation, one, kind, answer)

        self._background(run)

    def _decided(self, generation, one: dict, kind: str, answer: dict | None):
        if generation != self.generation:
            return
        if answer is not None:
            self.conversation.consent = answer
            self.requests = [row for row in requests.unanswered(answer) if not self.conversation.about or row["object"] == self.conversation.about]
            if answer["waits"]:
                self.note("— " + t("line", "about", what=called("answer", kind), said=called("consent", "held")))
            elif not answer["entered"]:
                self.note(requests.reason(answer.get("reason")), "red")
            elif kind in (requests.ALLOW, requests.WITHDRAW):
                self.note("— " + t("line", "about", what=f"{requests.program_text(one.get('program', requests.EXECUTE))} · {requests.name_of(one['object'], answer)}",
                                         said=called("rule", "agent" if kind == requests.ALLOW else "nobody")))
        if "number" in one:
            self.answering.discard(requests.key(one))
        self._next_request()

    def _choose(self, step: int):
        self.ask["at"] = max(0, min(self.ask["at"] + step, len(self.ask["options"]) - 1))

    def _note_field(self):
        """Tab: a line for a note that goes with the answer; again: close it. The answer to a request has none."""
        if self.ask.get("request"):
            return
        self.ask["note"] = not self.ask["note"]
        self.buffer.set_document(Document(""))

    def _answer(self, index: int, note=None):
        """Answer the approval with its option `index`; a note typed goes with it."""
        ask = self.ask
        if ask.get("request"):
            return self._answer_request(ask["request"], ask["options"][index][0])
        remember = ask["options"][index][0]
        if note is None:
            note = self.buffer.text.strip() if ask["note"] else ""
        conversation = self.conversation
        self._asked(None)
        if remember is None:
            self._background(command, conversation, "deny", {"reason": note, "request_id": ask["request_id"]})
        else:
            self._background(command, conversation, "approve",
                             {"remember": remember, "reason": note, "request_id": ask["request_id"]})

    def _decline(self):
        """Esc on an approval: declined, as "no" without a note."""
        self._answer(self.ask["no"], note="")

    def _item(self, item, record) -> list:
        """Chat scrollback stays compact; program details belong to the transcript."""
        kind, text = item["kind"], item["text"]
        if not text.strip():
            return []
        if kind == "task" and self._pop_echo(text):
            return []
        if kind in ("task", "user"):
            return [Text("› " + text, style="bold")]
        if kind == "finished":  # finish(answer) in a program, or the reply that said it
            answer = str(record.get("text") or "").strip()
            if answer and answer != self.said:
                self.answers.append(answer)
            return [] if not answer or answer == self.said else [Answer(answer), Text("")]
        if kind in ("message", "thought", "finish", "verify_ask", "invalid"):
            self.said = text.strip()
            self.answers.append(text.strip())
            return [Answer(text), Text("")]
        if kind == "reasoning":
            mode = getattr(self, "thinking_mode", "collapsed")
            if mode == "expanded":
                return [Text("\n".join(formats.clip_lines(text, 12)), style="dim italic")]
            if mode == "collapsed" and text.strip():
                sec = record.get("thinking_seconds") if isinstance(record, dict) else None
                if sec is None and isinstance(record, dict):
                    sec = record.get("seconds")
                timed = isinstance(sec, (int, float)) and sec >= 0
                return [Text(t("conversation", "thought", time=took_text(sec)) if timed else t("conversation", "thought a while"), style="dim")]
            return []
        if kind == "program":
            self.programs += 1
            self.program = {"number": self.programs, "code": text,
                            "lexer": "python" if item["keys"].get("reply") == "python" else "json"}
            return []
        if kind in DETAILS and self.program is not None:
            return []  # in the transcript
        if kind == "state":
            status = item["keys"].get("status")
            return [] if status == "IDLE" else [Text(f"— {text}" + (t("conversation", "goes on with a message") if status == "PAUSED" else ""), style="dim")]
        if kind == "approval_request" or kind == "outcome" and (record.get("outcome") or {}).get("success") is None:
            return []  # the approval box asks; an outcome nothing scored says nothing
        if kind == "physical_request":  # asked in the approval box; its answer is a line of its own
            return []
        agent = record.get("agent") if kind.startswith("agent") else None
        if agent:
            colour = AGENT_COLOURS[sum(map(ord, str(agent))) % len(AGENT_COLOURS)]
            return [Text.assemble((f"◆ {agent} ", f"bold {colour}"), (line, ROLES.get(role, "")))
                    for role, line in item_lines(item)]
        return [Text(line, style=ROLES.get(role, "")) for role, line in item_lines(item)]

    def _ended(self, record, items) -> list:
        """The program's `cell` record: one line for it; its result and output are the transcript's."""
        done, self.program = self.program, None
        self.last_program = done
        result = record.get("result") or {}
        done.update(status=result.get("status"), seconds=result.get("seconds"))
        return [self._program_line(done)]

    def _program_line(self, program) -> Text:
        status = program.get("status") or "?"
        style = "green" if status in ("ok", "finished") else "red" if status in ("error", "failed", "timeout") else "yellow"
        key = self.keymap.key("app:toggleTranscript")
        return Text.assemble((t("program", "ran", number=program['number']), "#5f87ff"), " · ",
                             (t("program state", status) if status in TEXTS["program state"] else status, style),
                             f" · {formats.duration(program.get('seconds'))}" if program.get("seconds") is not None else "",
                             (t("program", "expand", key=key) if key else "", "dim"))

    def _program_lines(self, program) -> list:
        """A program it asks to run: its number and its code."""
        return [Text(t("program", "begins", number=program['number']), style="#5f87ff"),
                Syntax(program["code"], program["lexer"], word_wrap=True)]

    def transcript_text(self, everything=False) -> str:
        """The transcript viewer's text: every record of the conversation in detail (a
        program's code and whole output, a call's model, tokens and time), the last turns
        unless `everything`."""
        if isinstance(self.conversation, life.AgentChat):
            before = self.__dict__.get("_transcript_records") or []
            rows = life.details([*before, *life.since(before, self.seen)], live=self.live)
        else:
            rows, names, programs = [], {}, 0
            for record in self.seen:
                when = time.strftime("%H:%M:%S", time.localtime(record["time"])) if record.get("time") else "--:--:--"
                lines, turn = [], False
                for item in transcript.items(record, names, timeline=True):
                    turn = turn or item["kind"] in ("task", "user")
                    if item["kind"] == "program":
                        programs += 1
                        lines.append(f"{when}  {t('program', 'begins', number=programs)}")
                        lines += ["    " + line for line in item["text"].splitlines()]
                    elif item["kind"] in ("output", "cell_error", "unhandled"):
                        lines += ["    " + line for line in item["text"].splitlines()]
                    else:
                        lines += [f"{when}  {line}" for _, line in item_lines(item) if line.strip()]
                if lines:
                    rows.append((turn, lines))
        if not rows:
            return t("conversation", "empty")
        turns = [index for index, (turn, _) in enumerate(rows) if turn]
        if not everything and len(turns) > LAST_TURNS:
            rows = rows[turns[-LAST_TURNS]:]
        return "\n".join(line for _, lines in rows for line in lines)

    # What the user does.

    def submit(self, text: str):
        line = text.strip()
        if self.ask is not None and self.ask.get("note"):
            self._answer(self.ask["at"], note=line)
            return
        if not line:
            return
        if line.startswith("!"):
            self._shell(line.lstrip("!").strip(), send=not line.startswith("!!"))
            return
        if line.startswith("/"):
            name, _, rest = line[1:].partition(" ")
            if self.run_command(name, rest.strip()):
                return
            self.note(self._unknown(name), "red")
            return
        full, images = self.attachments.expand(line)
        files = [str(Path(quoted or bare).expanduser().resolve()) for quoted, bare in FILE.findall(line)
                 if Path(quoted or bare).expanduser().exists()]
        self.send(full, [*files, *[path for path in images if path not in files]], shown=line)

    def run_command(self, name: str, rest: str = "") -> bool:
        """Do the command /name (by its name, an alias, or a skill's name); False when there is none."""
        found = find(name)
        if found is None:
            skill = next((row for row in self.skills if row[0] == name), None)
            if skill is None:
                return False
            self.send(t("conversation", "use skill", skill=skill[0]) + (f" {rest}" if rest else ""))
            return True
        name, found = found
        why = self.available(name)
        if why is not None:
            self.note(why, "yellow")
        elif found.identity is not None and self._identity_chat():
            self._answer_by_command(name == "approve", rest)
        elif found.method:
            if self.conversation is None:
                self.note(t("command", "no conversation"), "red")
            else:
                if name == "approve" and rest:
                    first_word, _, reason_rest = rest.strip().partition(" ")
                    if first_word.lower() in ("once", "step", "app", "session", "place", "always"):
                        values = {"remember": first_word.lower()}
                        if reason_rest.strip():
                            values["reason"] = reason_rest.strip()
                    else:
                        values = {"remember": rest.strip()}
                else:
                    values = {found.takes[0]: rest} if found.takes else {}
                if self.ask is not None and "request_id" in found.takes:
                    values["request_id"] = self.ask["request_id"]
                    self._asked(None)
                self._background(command, self.conversation, name, values)
        else:
            method = getattr(self, "do_" + name.replace("-", "_"), None)
            if method is not None:
                method(rest)
            else:
                entry = next((row for row in extensions.chat_commands(surface="tui") if row["name"] == name), None)
                handler = entry.get("tui") if entry else None
                if callable(handler):
                    try:
                        res = handler(self, rest)
                    except Exception as error:  # noqa: BLE001
                        self.problem(error)
                    else:
                        if asyncio.iscoroutine(res):
                            self.app.create_background_task(self._guarded(lambda coro=res: coro))
        return True

    def available(self, name: str):
        """Why the command /name is not offered in this conversation, and what is instead (None: it is). The
        commands of a session are for a session, /tree for an identity, and /experiment comes
        with the eval package."""
        identity = self._identity_chat()
        if name in SESSION and (self.conversation is None or identity):
            return t("command", "for a session with another", name=name)
        if name == "clear" and identity:
            return t("command", "one main conversation")
        if name in OWN and identity:
            return t("command", "for a session", name=name)
        if name == "tree" and not getattr(self, "identity", None):
            return t("command", "for an agent", name=name)
        if name in IDENTITY and not identity:
            return t("command", "for its conversation", name=name)
        if name == "experiment":
            if "_eval" not in self.__dict__:
                from ..extensions import first

                self._eval = first("doctor_experiment") is not None
            return None if self._eval else t("command", "needs eval", name=name)
        return None

    def offered(self) -> dict:
        """The commands of this conversation, by their names, with what each takes and is here."""
        here = {name: found for name, found in all_commands().items() if not found.hidden and self.available(name) is None}
        if not self._identity_chat():
            return here
        return {name: found._replace(words=found.identity, note=t("commands", f"{name} here")) if found.identity is not None else found for name, found in here.items()}

    def _unknown(self, name: str) -> str:
        """Claude Code's answer to a command that is none, with the nearest one when there is one."""
        here = self.offered()
        names = [*here, *[alias for row in here.values() for alias in row.aliases], *[row[0] for row in self.skills]]
        near = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
        return t("command", "unknown", name=name) + (t("command", "did you mean", near=near[0]) if near else "")

    def _learning_now(self, conversation, generation=None):
        """Where the conversation stands, if it learns its environment (the status line's)."""
        run = getattr(conversation, "run", None)
        if run is None or conversation is not self.conversation or (generation is not None and generation != self.generation):
            return
        now = self._host().learning(run)
        self._later(self._learned, conversation, now, generation)

    def _learned(self, conversation, now, generation=None):
        if conversation is self.conversation and (generation is None or generation == self.generation):
            self.learning = now if now.get("active") else None
            self.app.invalidate()

    def send(self, text, files=(), learn=None, shown=None):
        """A message: to the conversation, or the first of a new one (`learn`: one that learns
        its environment for that many minutes, True: the settings'). `shown`: the message as
        the input box had it (its long pastes as chips). What an identity does not take now
        waits at the host, and is listed over the input until then."""
        shown = shown or text
        if isinstance(self.conversation, life.AgentChat):
            conversation = self.conversation
            generation = self.generation
            kept = self.attachments.kept(shown)
            if conversation.read_only:
                self.note(t("conversation", "read only"), "yellow")
                self._put(shown, kept)
                return
            if not self.unsent:
                self._print(Text("› " + shown, style="bold"))
                self._push_echo(text)

            def tell():
                try:
                    conversation.send(text, files)
                except Exception as error:
                    def failed(err=error):
                        if generation != self.generation:
                            return
                        self._drop_echo(text)
                        self.problem(err)
                        self._restore_draft(shown, kept)

                    self._later(failed)

            self._background(tell)
        elif self.status == "starting":
            self.pending.append((text, files))
        elif self.conversation is not None and self.status not in ENDED:
            self._background(_message, self.conversation, text, files)
        elif self.conversation is not None and self.parked:
            # The host parked it for its workspace: the message continues it.
            self._background(self._continue, self.conversation.run, text, files, self.generation)
        elif self.start is None:
            self.note(t("conversation", "ended"), "red")
        else:
            if self.model_entry is not None and not self._refresh_next_model():
                self.note(self.next_model_problem, "red")
                return
            generation = self.generation
            self.pending = []
            self.before_start = self.status
            self.status, self.since = "starting", time.time()
            self._push_echo(text)
            self._print(Text("› " + shown, style="bold"))

            place, self.environment = self.environment, None
            agents, self.agents_on = self.agents_on, False
            model_entry, model_effort = self.model_entry, self.model_effort

            def begin():
                # Where it works: what /environment picked, else the opening choice below.
                nonlocal place
                try:
                    while True:
                        if generation != self.generation:
                            return
                        try:
                            host, conversation = self.start(text, files, log=lambda message: self._later(self._starting, message, generation),
                                                                 **({"learn": learn} if learn is not None else {}),
                                                                 **({"model_entry": model_entry, "reasoning_effort": model_effort}
                                                                    if model_entry else {}),
                                                                 **({"workspace": place[0], "folder": place[1]} if place else {}),
                                                                 **({"agents": True} if agents else {}))
                            break
                        except ChoiceRequired as error:
                            if generation != self.generation:
                                return
                            if error.choice.get("per_conversation"):
                                # (Opened by the Enter that sent the message: that key press
                                # must not answer it.)
                                place = asyncio.run_coroutine_threadsafe(
                                    self._choose_environment(error.choice, settle=SETTLE, generation=generation), self.app.loop).result()
                                if place is None:
                                    self._later(self._cancel_start, shown, generation)
                                    return
                                continue
                            accepted = asyncio.run_coroutine_threadsafe(
                                self._choose_first_use(error.choice, generation=generation), self.app.loop).result()
                            if not accepted:
                                self._later(self._cancel_start, shown, generation)
                                return
                except Exception as error:
                    # As before the message: an ended conversation stays ended, and the next
                    # message starts a new one again.
                    self._later(self._failed_start, generation, error, shown)
                    return
                self._later(self._started, conversation, generation, host)

            threading.Thread(target=begin, daemon=True).start()

    def interrupt(self):
        """Esc or Ctrl+C while it works: what runs stops, and what it did is kept."""
        conversation = self.conversation
        if conversation is None or self.interrupted:
            return
        if isinstance(conversation, life.AgentChat):
            self.interrupted = True  # until its next "agent_state"
            self.app.invalidate()
            self._background(conversation.stop)
        elif self.status == "RUNNING":
            self.interrupted = True
            self._background(conversation.pause)
            self.note(t("conversation", "interrupted"))

    def _shell(self, line: str, send: bool):
        """!command: run it here (in this directory), show its output, and give it to the agent
        with the command (send)."""
        if not line:
            return

        origin, generation = self.conversation, self.generation

        def deliver(output):
            message = t("conversation", "ran here", line=line, output=formats.clip(output, 20000))
            if origin is not None and origin is self.conversation:
                self.send(message)
            elif origin is not None:
                self._background(_message, origin, message, ())
            elif generation == self.generation:
                self.send(message)
            else:
                self.note(t("conversation", "output not sent"))

        def run():
            try:
                from ..core.procs import hidden_window_kwargs

                # Detach stdin (`DEVNULL`) so background `!cmd` never competes with the TUI's
                # raw-mode terminal input or blocks on inherited non-console stdin handles
                # (direct `CONIN$` opens on Windows still obey `timeout=600`).
                done = subprocess.run(line, shell=True, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                      encoding=locale.getpreferredencoding(False),
                                      errors="replace", timeout=600, **hidden_window_kwargs())
                output = (done.stdout + done.stderr).rstrip() + ("" if done.returncode == 0 else t("conversation", "exit", returncode=done.returncode))
            except subprocess.TimeoutExpired:
                output = t("conversation", "too long")
            self._later(self._print, Text(f"! {line}", style="bold"), Text("\n".join(formats.clip_lines(output, 40)),
                                                                              style="dim"))
            if send:
                self._later(deliver, output)

        threading.Thread(target=run, daemon=True).start()

    # Starting a conversation of the app's agent.

    async def _choose_first_use(self, choice, generation=None):
        """No initial answer: Enter on the placeholder does not save a preference."""
        if generation is not None and generation != self.generation:
            return False
        options = choice["options"]
        while True:
            if generation is not None and generation != self.generation:
                return False
            picked = await self._view(views.choose(choice["title"],
                [t("start", "choose"), *[row["label"] for row in options]],
                hint=t("start", "once hint")))
            if generation is not None and generation != self.generation:
                return False
            if picked is None:
                return False
            if picked == 0:
                continue
            changes = {choice["section"]: {choice["key"]: options[picked - 1]["value"]}}
            def save():
                if generation is not None and generation != self.generation:
                    return False
                host = self._host()
                if generation is not None and generation != self.generation:
                    return False
                host.post("/api/app/settings", changes)
                return True

            return await asyncio.to_thread(save)

    def _open_environment(self):
        """A conversation opens: ask where it works before the first message is typed, when
        the setting asks (session.environment) and the command line named none. The last
        choice is highlighted and Enter takes it; Esc leaves it for the first message."""
        if self.start is None or getattr(self.start, "named", False) or self.environment is not None:
            return

        async def ask():
            offered = await asyncio.to_thread(lambda: self._host().get("/api/app/environments"))
            if offered.get("setting") != "ask" or self.conversation is not None or self.status is not None:
                return
            place = await self._choose_environment({
                "title": t("start", "where"), "selected": offered.get("selected"),
                "folder": offered.get("folder"),
                "options": [{**row, "name": row["label"]} for row in offered["options"]]})
            if place is not None and self.conversation is None:
                self.environment = place
                self.note(t("start", "works in", place=environment_name(place)) + t("start", "change it"))
                self.app.invalidate()

        self.app.create_background_task(self._guarded(ask))

    async def _choose_environment(self, choice, settle=0.0, generation=None):
        """The opening choice of a new conversation: where it works. The last choice is
        highlighted and Enter takes it; with none yet, nothing is preselected. A kind bound
        to a folder then asks for the folder (this directory inside a repository, else the
        last one). (kind, folder), or None when cancelled. Nothing is saved as a setting."""
        if generation is not None and generation != self.generation:
            return None
        options = choice["options"]
        values = [row["value"] for row in options]
        chosen = choice.get("selected") in values
        rows = [environment_row(row) for row in options]
        while True:
            if generation is not None and generation != self.generation:
                return None
            picked = await self._view(views.choose(
                choice["title"], rows if chosen else [t("start", "choose"), *rows],
                current=values.index(choice["selected"]) if chosen else 0, settle=settle,
                hint=t("start", "each hint")))
            if generation is not None and generation != self.generation:
                return None
            if picked is None:
                return None
            if not chosen:
                if picked == 0:
                    continue
                picked -= 1
            row = options[picked]
            if not row.get("folder"):
                return row["value"], None
            folder = await self._view(views.ask(t("start", "folder", name=row.get('name') or row['value']),
                                                default_folder(choice.get("folder")),
                                                hint=t("start", "folder hint")))
            if generation is not None and generation != self.generation:
                return None
            if folder and folder.strip():
                return row["value"], str(Path(folder.strip()).expanduser())

    def _failed_start(self, generation, error, text=""):
        """The conversation did not start: say why and what to do, and give the message back
        to the input box so that it is sent again once the cause is gone."""
        if generation != self.generation:
            return
        discarded, self.pending = len(self.pending), []
        self.status, self.starting = self.before_start, None
        self.problem(error, t("start", "failed"))
        if text and not self.buffer.text:
            self._put(text)
            self.note(t("start", "kept") +
                      (t("start", "typed after", discarded=discarded) if discarded else ""))
        elif discarded:
            self.note(t("start", "typed meanwhile", discarded=discarded))

    def _cancel_start(self, text, generation=None):
        if generation is not None and generation != self.generation:
            return
        self.status, self.starting = self.before_start, None
        self.pending = []
        self._put(text)  # typing goes on from its end, as before it was sent
        self.note(t("start", "cancelled"))

    def _starting(self, message, generation=None):
        """What starting the conversation says (the session host starting): the working line's."""
        if generation is not None and generation != self.generation:
            return
        text = str(message).removeprefix("harness: ").split(" (log:")[0]
        self.starting = text[:1].upper() + text[1:]
        self._later(self.app.invalidate)

    def _started(self, conversation, generation=None, host=None):
        if generation is not None and generation != self.generation:
            return
        pending, self.pending = self.pending, []
        if host is not None:
            self.host = host
        self.starting = None
        since = self.since
        self._follow(conversation)
        self.status, self.since = "RUNNING", since
        for text, files in pending:
            self._background(_message, conversation, text, files)
        self.pending = []

    def _continue(self, session, text=None, files=(), generation=None):
        """Go on with the ended session `session` in its own id (the host starts it again
        from what it kept), then send it `text`."""
        if generation is None:
            generation = self.generation
        conversation = self._host().resume_session(session)
        if text is not None:
            _message(conversation, text, files)
        self._later(self._resumed, conversation, generation)

    def _resumed(self, conversation, generation):
        if generation == self.generation:
            self._follow(conversation)

    def _leave(self):
        """No conversation shown (the one that was goes on)."""
        self.stop.set()
        self.generation += 1
        self.pending, self.starting = [], None
        self.conversation, self.status, self.lanes = None, None, Lanes()
        self._asked(None)
        self.learning, self.live, self.unsent = None, None, []
        self.seen, self.answers = [], []
        self._reset()
        self._refresh_next_model()

    def _refresh_next_model(self, *, rows=None, initial_name=None):
        """Keep the explicit next route, including an invalid one, until /model replaces it."""
        problem, label = None, initial_name
        if self.model_entry is not None:
            if initial_name is None:
                try:
                    if rows is None:
                        from ..model_list import select

                        row = select(data(), self.model_entry)
                    else:
                        row = next((row for row in rows if row["enabled"] and row["id"] == self.model_entry), None)
                    if row is None:
                        raise ValueError(t("model", "unavailable"))
                    from ..onboarding import model_name

                    label = model_name(row)
                except (OSError, ValueError):
                    self.model_effort = None
                    label = t("model", "unavailable")
                    problem = t("model", "choose first")
        else:
            try:
                from ..model_list import select

                # The model in use by its own name, as its list has it (never its source's).
                from ..onboarding import model_name

                found = select(data(), native=True)
                label = model_name(found) if found else None
                if not label:
                    from ..providers import load

                    label = load(data())["model"]
            except Exception:
                label = self.model
        self.next_model_label, self.next_model_problem = label, problem
        if self.conversation is None or isinstance(self.conversation, life.AgentChat):
            self.model = label
        return problem is None

    def _model_catalog(self, *, prefer_host: bool = True, fallback: bool = True) -> list:
        """Read model list from Host API /api/app/models when connected, falling back to local model_list."""
        host = getattr(self.conversation, "host", None) or getattr(self, "host", None)
        if prefer_host and host is not None:
            try:
                res = host.get("/api/app/models")
                if isinstance(res, dict) and isinstance(res.get("models"), list):
                    return res["models"]
            except Exception:  # noqa: BLE001
                pass
        if not fallback:
            return []
        from ..model_list import models

        return models(data())

    def _host(self, start=True):
        if self.host is None:
            from ..host import Host

            self.host = Host.connect(start=start)
        return self.host

    def _switch(self, host, chat, title, about=None, files=()):
        self.echoed = []
        self._between(title)
        self._follow(life.AgentChat(host, self.identity, chat, title, about, files))

    async def _edit(self, path, say=True):
        """`path` in the user's editor ($VISUAL, $EDITOR; notepad on Windows, vi elsewhere), until it closes."""
        from shlex import split

        if say:
            self.note(t("editor", "editing", path=path))
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ("notepad.exe" if os.name == "nt" else "vi")
        words = [editor] if os.path.isfile(editor) else split(editor, posix=os.name != "nt")
        self._report_keys(False)
        try:
            async with in_terminal():
                result = await asyncio.to_thread(subprocess.run, [*words, str(path)], check=False)
        finally:
            self._report_keys(True)
        if result.returncode:
            raise ValueError(t("editor", "failed", returncode=result.returncode))

    async def _request(self, function, *args, **kwargs):
        """A host read may finish after cancellation, but never applies its abandoned result."""
        task, generation = asyncio.current_task(), self.generation
        self.waiting = task
        self.app.invalidate()
        try:
            result = await asyncio.to_thread(function, *args, **kwargs)
            if generation != self.generation:
                raise asyncio.CancelledError
            return result
        finally:
            if self.waiting is task:
                self.waiting = None
                self.app.invalidate()

    async def _guarded(self, function):
        try:
            await function()
        except asyncio.CancelledError:
            self.note(t("conversation", "stopped waiting"))
        except Exception as error:
            if isinstance(error, (HostGone, OSError)):
                self.host = None
            self.problem(error)


def _records(conversation, host, stop):
    """The records of a session as they come, with what an identity's conversation says of its own: that the host does not
    answer or does again ("connection"), and that something cannot be read ("unread")."""
    after = -1
    while not stop.is_set():
        try:
            for record in conversation.records(after=after, stop=stop):
                after = record.get("seq", after)
                yield record
            return
        except HostGone as error:
            yield {"event": "connection", "error": error}
            while not _reached(conversation, host):
                if stop.wait(RECONNECT):
                    return
            yield {"event": "connection", "error": None, "host": host}
        except Problem as error:  # refused: nothing of it can be read
            yield {"event": "unread", "error": error}
            return
        except Exception as error:  # noqa: BLE001 - on with the record after it
            yield {"event": "unread", "error": error}
            after += 1
            stop.wait(RECONNECT)


def _reached(conversation, host) -> bool:
    """Whether the host answers for a session, where it runs now."""
    if host is not None:
        host.find_again()
        conversation.url, conversation.token = host.url, host.token
    try:
        conversation.describe()
    except Problem:  # it answers
        return True
    except (OSError, HTTPException):
        return False
    return True


class Offered(CompletionsMenuControl):
    """The list under the input. A long name leaves room for what is said of it: beside that it takes two fifths of the width at most."""

    def _get_menu_width(self, max_width, complete_state):
        wide, said = super()._get_menu_width(max_width, complete_state), self._get_menu_meta_width(max_width, complete_state)
        return min(wide, max(max_width * 2 // 5, max_width - said))


class Completions(Completer):
    """/ the commands, their aliases and the skills, as Claude Code's menu matches them (a
    name or alias from its start or from a word in it, the separators ignored); a command's
    words (/approve, /model, /effort); @ the paths under this directory."""

    def __init__(self, chat=None):
        self.chat = chat
        self.paths = PathCompleter(expanduser=True)

    def commands(self, typed: str):
        """(name, words, note) of each command or skill that `typed` names, best first."""
        wanted = re.sub(r"[-_:]", "", typed.lower())
        first, later = [], []
        offered = self.chat.offered() if self.chat is not None else {name: found for name, found in all_commands().items() if not found.hidden}
        rows = [(name, found.words, found.note, (name, *found.aliases)) for name, found in offered.items()]
        rows += [(name, "", about, (name,)) for name, about in getattr(self.chat, "skills", ()) if name not in all_commands()]
        for name, words, note, names in rows:
            plain = [re.sub(r"[-_:]", "", known) for known in names]
            if any(known.startswith(wanted) for known in plain):
                first.append((name, words, note))
            elif any(part.startswith(wanted) for known in names for part in re.split(r"[-_:]", known)[1:]):
                later.append((name, words, note))
        # The command the letters spell exactly comes first (/agent before /agents).
        exact = [row for row in first if typed.lower() in dict((name, names) for name, _, _, names in rows)[row[0]]]
        return exact + [row for row in first if row not in exact] + later

    def get_completions(self, document, event):
        text = document.text_before_cursor
        if text.startswith("/") and " " not in text:
            found = self.commands(text[1:])
            for name, words, note in found:
                yield Completion(f"/{name}", -len(text), display=f"/{name} {words}".strip(), display_meta=note)
            if not found:
                yield Completion(text, -len(text), display=f'{t("command", "none")} "{text}"')
            return
        if text.startswith("/") and text.count(" ") == 1:
            name, _, started = text[1:].partition(" ")
            known = find(name)
            for value in self.words(known[0] if known else name):
                if value.startswith(started) and value != started:
                    yield Completion(value, -len(started))
            if known:
                return
        middle = re.search(r"(?<=\s)/([a-z][\w-]*)$", text)
        if middle:
            for name, words, note in self.commands(middle.group(1)):
                if name.startswith(middle.group(1)):
                    yield Completion(f"/{name}", -len(middle.group()), display=f"/{name}", display_meta=note)
            return
        found = re.search(r'(?:^|[^A-Za-z0-9._%+-])@("?)([^\s@"]*)$', text)
        if found:
            quote, raw = found.group(1), found.group(2)
            replace_len = len(quote) + len(raw)
            for completion in self.paths.get_completions(Document(raw), event):
                path = raw[:len(raw) + completion.start_position] + completion.text
                quoted = f'"{path}"' if " " in path else path
                yield Completion(quoted, -replace_len, display=completion.display,
                                 display_meta=t("conversation", "folder") if Path(path).is_dir() else "")

    def words(self, name: str) -> list:
        """The words the command /name takes that can be listed."""
        if name == "approve":
            return ["always"] if self.chat is not None and self.chat._identity_chat() else list(APPROVE_WORDS)
        if name == "mode":
            return ["plan", "ask", "auto", "full"]
        if name == "effort":
            try:
                from ..model_list import select

                chat = self.chat
                conv = getattr(chat, "conversation", None)
                entry_id = (getattr(conv, "model", None) if isinstance(conv, life.AgentChat) else None) or getattr(chat, "model_entry", None)
                row = select(data(), entry_id, native=True)
                efforts = [str(level) for level in ((row or {}).get("efforts") or ()) if level and level != "default"]
                if efforts:
                    return ["default", *efforts]
            except (OSError, ValueError):
                pass
            return ["default", "low", "medium", "high"]
        if name == "model":
            try:
                from ..model_list import models

                return [row["model"] for row in models(data()) if row["enabled"]]
            except (OSError, ValueError):
                return []
        for row in extensions.chat_commands(surface="tui"):
            if row["name"] == name and callable(row.get("completions")):
                try:
                    return list(row["completions"](self.chat) or ())
                except Exception:
                    return []
        return []


class Placeholder(Processor):
    """What the empty input box is for, dim."""

    def __init__(self, chat):
        self.chat = chat

    def apply_transformation(self, given):
        if given.document.text or given.lineno:
            return Transformation(given.fragments)
        chat = self.chat
        ask = chat.ask
        words = (f"{say('answer.why')}" if ask and ask.get("note") else "" if ask or chat.search is not None else
                 t("conversation", "try") if chat.conversation is None or not chat.seen else "")
        return Transformation(given.fragments + [("class:placeholder", words)])


# Seconds a choice opened by sending a message does not take Enter (views.choose settle).
SETTLE = 0.6


def _nothing(completion) -> bool:
    """Whether the completion is the line of the list that says that no command matches, which is no suggestion."""
    return completion.display_text.startswith(t("command", "none"))


def environment_row(row) -> str:
    """One environment of the opening choice as its line: the label, what it is, a note."""
    text = row.get("name") or row.get("label") or row["value"]
    text += f" — {row['about']}" if row.get("about") else ""
    return t("line", "aside", what=text, said=row["note"]) if row.get("note") else text


def default_folder(last=None) -> str:
    """The folder a project choice starts from: this directory when it is inside a
    repository, else the last folder chosen, else this directory."""
    here = Path.cwd()
    if any((parent / ".git").exists() for parent in (here, *here.parents)):
        return str(here)
    return str(last or here)


def _message(conversation, text, files):
    if files:
        conversation.send_message(text, files=files)
    else:
        conversation.send_message(text)


def _stamp(path):
    try:
        found = Path(path).stat()
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size

