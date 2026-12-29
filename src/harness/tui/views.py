"""The full-screen views of the terminal chat, each opened over it and closed back to it:
a picker (sessions, conversations, models), the settings (settings.SCHEMA, whatever the
packages add), the packages (packages/describe.py, as the-harness install / remove / list),
the libraries of what the agent learned (runtime/learning/learner.py) and the timeline
(core/lanes.py: the GUI's lanes, as bars under an axis).

Every list moves with one set of keys, the keymap's Select context (keymap.py: Up, Down,
Ctrl+P, Ctrl+N, PgUp, PgDn, Home, End, Enter, Esc, as Claude Code's lists), typing filters a
picker, ? shows the keys of the view, and a view with nothing in it says so."""

import asyncio
import threading
import time

from prompt_toolkit.application import Application, get_app, in_terminal
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import AfterInput, PasswordProcessor
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.text import Text

from ..core import format as formats
from ..core import lanes as timeline_lanes
from ..texts import t
from ..words import word
from . import keymap as keymaps, keys as keyboard, timeline_rows

# What asks for a look: read on a light terminal as well as on a dark one, where the terminal's own yellow is not.
AMBER = "#af5f00"
STYLE = Style.from_dict({"title": "bold", "selected": "reverse", "dim": "#888888", "error": "#ff5f5f",
                         "lane.model": "#d787ff", "lane.verifier": "#5fd7d7", "lane.program": "#5f87ff",
                         "lane.agent": "#5fd7d7", "lane.env": AMBER, "lane.other": "#5fd787"})
# Characters of a lane's name on the timeline.
LABEL = 24


def use(keymap) -> None:
    """The keymap the views take their keys from (the chat's, with the user's own keys)."""
    global _keymap
    _keymap = keymap


_keymap = None


def _map():
    return _keymap or keymaps.Keymap(keymaps.defaults())


def _bound(context: str, handlers: dict, close=None) -> KeyBindings:
    """The keys of a view: the keymap's of `context` (the same keys in every list: Select),
    Escape taken at once, Ctrl+C closing as Escape does, and a carrier typing nothing."""
    bound = KeyBindings()
    for carrier in keyboard.carriers().values():
        bound.add(carrier)(lambda event: None)
    _map().bind(bound, context, handlers, eager={("escape",)})
    if close is not None:
        bound.add("c-c")(close)
    return bound


def hint_of(enter: str = "", *, move=True, filter=False, back: str = "back", more: str = "") -> str:
    """The keys at the foot of a view: what Enter and Esc do there, by their names in texts.py ("act"), and `more` that it takes."""
    return " · ".join([*([t("hint", "move")] if move else []), *([t("hint", "enter", does=t("act", enter))] if enter else []), *([more] if more else []),
                       *([t("hint", "filter")] if filter else []), t("hint", "esc", does=t("act", back))])


def _foot(hint: str, keys: dict | None = None):
    """The last line of a view: `hint`, with what `keys` do before the last of it, and ? for all of them. What a narrow terminal has no room for is left to ?."""
    *rest, leave = hint.split(" · ")
    rest += [f"{key} {does}" for key, does in (keys or {}).items()]

    def line():
        room, shown = get_app().output.get_size().columns, list(rest)
        while shown and formats.cells(" · ".join([*shown, leave, t("hint", "keys")])) > room:
            shown.pop()
        return [("class:dim", " · ".join([*shown, leave, t("hint", "keys")]))]

    return Window(FormattedTextControl(line), height=1)


def _keys_of(context: str, actions) -> str:
    """The lines ? shows in a view: each action's keys and what it does."""
    found = _map()
    return "\n".join(f"  {formats.fit(' / '.join(found.of(action)) or t('list', 'unbound'), 22)} {keymaps.does(action)}"
                     for action in actions if keymaps.ACTIONS[action] == context)


SELECT = ("select:previous", "select:next", "select:pageUp", "select:pageDown", "select:first", "select:last",
          "select:accept", "select:cancel")


async def choose(title: str, rows: list[str], *, hint: str = "", current: int = 0, typed: bool = False,
                 text: str = "", settle: float = 0.0, empty: str = "", about=None,
                 keywords: list[str] | None = None):
    """A full-screen list to pick from, under `text` (lines about it), filtered as the user
    types: the index picked (in `rows`), None when closed; with `typed`, Enter on a text that
    matches nothing returns it. `settle`: seconds after it opens in which Enter is not
    taken: a view that opens because the user pressed Enter (a message was sent) must not
    be answered by that same key press. `empty`: what it says when there are no rows.
    `about`: what is said of each row under the list while it is the one chosen (else the
    whole row). `keywords`: extra text per row to match without displaying it.
    Its keys are the keymap's Select keys, as in every list; ? on an empty filter shows them."""
    query = Buffer(multiline=False)
    state = {"at": max(0, min(current, len(rows) - 1)), "help": False}
    opened = time.monotonic()
    searchable = rows if keywords is None else [f"{row} {extra}" for row, extra in zip(rows, keywords, strict=True)]

    def shown():
        words = query.text.lower().split()
        return [index for index, row in enumerate(searchable) if all(word in row.lower() for word in words)]

    def listing():
        found = shown()
        state["at"] = min(state["at"], max(len(found) - 1, 0))
        out = []
        for place, index in enumerate(found):
            out += [("class:selected" if place == state["at"] else "", f"{'❯' if place == state['at'] else ' '} {rows[index]}"),
                    ("", "\n")]
        if out:
            return out
        if not rows:
            return [("class:dim", f"  {empty or t('answer', 'empty')}")]
        return [("class:dim", "  " + t("list", "no match") + (t("list", "typed") if typed else ""))]

    def move(step):
        state["at"] = max(0, min(state["at"] + step, max(len(shown()) - 1, 0)))

    def accept(event):
        if time.monotonic() - opened < settle:
            return
        found = shown()
        event.app.exit(result=found[state["at"]] if found else (query.text.strip() or None) if typed else None)

    def close(event):
        event.app.exit(result=None)

    page = lambda event: max(1, event.app.output.get_size().rows - 8)  # noqa: E731
    bound = _bound("Select", {
        "select:previous": lambda event: move(-1), "select:next": lambda event: move(1),
        "select:pageUp": lambda event: move(-page(event)), "select:pageDown": lambda event: move(page(event)),
        "select:first": lambda event: move(-len(rows)), "select:last": lambda event: move(len(rows)),
        "select:accept": accept, "select:cancel": close}, close)

    @bound.add("?", filter=Condition(lambda: not query.text))
    def _(event):
        state["help"] = not state["help"]

    @bound.add("f2")
    async def _(event):
        found = shown()
        if found:
            state["at"] = min(state["at"], len(found) - 1)
            async with in_terminal(render_cli_done=False):
                await read(t("list", "row"), rows[found[state["at"]]])

    def selected():
        found = shown()
        state["at"] = min(state["at"], max(0, len(found) - 1))
        return (about or rows)[found[state["at"]]] if found else ""

    lines = [Window(FormattedTextControl([("class:title", title)]), height=1),
             Window(BufferControl(query), height=1, get_line_prefix=lambda *_: [("class:dim", t("list", "filter"))]),
             Window(height=1, char="─", style="class:dim"),
             Window(FormattedTextControl(listing, focusable=False, get_cursor_position=lambda: Point(0, state["at"])),
                    wrap_lines=False),
             Window(FormattedTextControl(selected), height=3, wrap_lines=True),
             ConditionalContainer(Window(FormattedTextControl(lambda: [("class:dim", _keys_of("Select", SELECT)
                                                                        + f"\n  {'F2':<22} {t('list', 'whole row')}")]),
                                         dont_extend_height=True), Condition(lambda: state["help"])),
             _foot(hint or hint_of("pick", filter=True, back="close"))]
    if text:
        lines.insert(1, Window(FormattedTextControl(text), wrap_lines=True, dont_extend_height=True))
    app = Application(Layout(HSplit(lines), focused_element=lines[2 if text else 1]), key_bindings=bound, style=STYLE,
                      full_screen=True)
    return await app.run_async()


async def browse(title: str, rows: list[str], *, top: str = "", hint: str = "", current: int = 0,
                 keys: dict | None = None, also: dict | None = None, headers=(), back: bool = False, empty: str = ""):
    """A full-screen list that is browsed rather than filtered, as a file manager is: `top`
    (a line under the title: where it is, a path), the rows in order (`headers`: indices of rows
    that name a group and are not picked), `hint` at the foot, `empty` when there are no
    rows, `keys`: {key: what it does}, `also`: {another key: the one of `keys` it is the same as}. Returns (key, index): "enter" on a row, one of `keys` pressed on a row (index None
    when there are no rows), "left" with `back` (← or Backspace: up a level); None when closed.
    It moves with the keymap's Select keys, as every list; ? shows them."""
    headers = set(headers)
    picks = [index for index in range(len(rows)) if index not in headers]
    state = {"at": picks.index(current) if current in picks else 0, "help": False}

    def listing():
        out = []
        chosen = picks[state["at"]] if picks else None
        for index, row in enumerate(rows):
            if index in headers:
                out += [("class:dim", f"  {row}"), ("", "\n")]
            else:
                out += [("class:selected" if index == chosen else "", f"{'❯' if index == chosen else ' '} {row}"),
                        ("", "\n")]
        return out or [("class:dim", f"  {empty or t('answer', 'empty')}")]

    def move(step):
        state["at"] = max(0, min(state["at"] + step, len(picks) - 1))

    def chosen():
        return picks[state["at"]] if picks else None

    def accept(event):
        if picks:
            event.app.exit(result=("enter", chosen()))

    def close(event):
        event.app.exit(result=None)

    page = lambda event: max(1, event.app.output.get_size().rows - 6)  # noqa: E731
    bound = _bound("Select", {
        "select:previous": lambda event: move(-1), "select:next": lambda event: move(1),
        "select:pageUp": lambda event: move(-page(event)), "select:pageDown": lambda event: move(page(event)),
        "select:first": lambda event: move(-len(rows)), "select:last": lambda event: move(len(rows)),
        "select:accept": accept, "select:cancel": close}, close)
    for key, same in {**{key: key for key in keys or ()}, **(also or {})}.items():
        bound.add(key)(lambda event, same=same: event.app.exit(result=(same, chosen())))
    if back:
        @bound.add("left")
        @bound.add("backspace")
        def _(event):
            event.app.exit(result=("left", None))

    @bound.add("?")
    def _(event):
        state["help"] = not state["help"]

    def cursor():
        found = chosen()
        return Point(0, found if found is not None else 0)

    parts = [Window(FormattedTextControl([("class:title", title)]), height=1)]
    if top:
        parts.append(Window(FormattedTextControl(top), height=1))
    parts += [Window(height=1, char="─", style="class:dim"),
              Window(FormattedTextControl(listing, focusable=True, get_cursor_position=cursor), wrap_lines=False),
              ConditionalContainer(Window(FormattedTextControl(lambda: [("class:dim", "\n".join([
                  _keys_of("Select", SELECT), *(f"  {' / '.join([key, *(other for other, same in (also or {}).items() if same == key)]):<22} {does}" for key, does in (keys or {}).items())]))]),
                                          dont_extend_height=True), Condition(lambda: state["help"])),
              _foot(hint or hint_of("open"), keys)]
    app = Application(Layout(HSplit(parts), focused_element=parts[-3]), key_bindings=bound, style=STYLE,
                      full_screen=True)
    return await app.run_async()


async def failed(title: str, error) -> None:
    """A failure inside a view, as every frontend says one: the reason, then what to do and
    where the log is (problems.lines)."""
    from ..problems import Problem, lines as problem_lines

    await read(title, "\n".join(problem_lines(error if isinstance(error, BaseException) else Problem(str(error)))))


async def confirm(title: str, text: str = "", yes: str = "", no: str = "") -> bool:
    """A question answered yes or no (no is the one chosen when it opens; Esc is no)."""
    return await choose(title, [no or t("answer", "no"), yes or t("answer", "yes")], text=text, hint=hint_of("pick", back="cancel")) == 1


async def ask(title: str, default: str = "", hint: str = "", secret: bool = False,
              *, placeholder: str = "", lines: bool = False, check=None) -> str | None:
    """One line typed full screen (a setting's value): the text, None when cancelled.
    `secret`: what is typed is not shown. `lines`: it has more than one, and Ctrl+J begins another.
    `check`: awaited with a text before it is taken; what it says is wrong is shown, and typing goes on."""
    field = Buffer(multiline=lines)
    wrong = {"said": "", "checking": False}
    field.text = default
    field.cursor_position = len(default)  # typing goes on from the end of what is there

    def close(event):
        event.app.exit(result=None)

    async def checked(event):
        text = field.text
        wrong["said"] = await check(text)
        wrong["checking"] = False
        if not wrong["said"] and field.text == text:
            event.app.exit(result=text)
        event.app.invalidate()

    def accept(event):
        if check is None or not field.text.strip():
            event.app.exit(result=field.text)
        elif not wrong["checking"]:
            wrong["checking"] = True
            event.app.create_background_task(checked(event))

    field.on_text_changed += lambda _: wrong.update(said="")
    bound = _bound("Select", {"select:accept": accept, "select:cancel": close}, close)
    if lines:
        bound.add("c-j")(lambda event: field.insert_text("\n"))
    processors = [PasswordProcessor()] if secret else []
    if placeholder:
        processors.append(AfterInput(lambda: "" if field.text else placeholder, style="class:dim"))
    body = Window(BufferControl(field, input_processors=processors), height=None if lines else 1, wrap_lines=lines,
                  get_line_prefix=lambda number, wrapped: "› " if not number and not wrapped else "  ")
    said = ConditionalContainer(Window(FormattedTextControl(lambda: [("class:error", f"✗ {wrong['said']}")]), wrap_lines=True, dont_extend_height=True), Condition(lambda: bool(wrong["said"])))
    app = Application(Layout(HSplit([Window(FormattedTextControl([("class:title", title)]), height=1), body, said,
                                     Window(FormattedTextControl([("class:dim", hint or hint_of("save", move=False, back="cancel"))]), height=1)]),
                             focused_element=body), key_bindings=bound, style=STYLE, full_screen=True)
    return await app.run_async()


async def read(title: str, text, *, live=None, end=False, toggle=None, close=(), keymap=None) -> None:
    """Read text (or a live text callback) on an alternate screen, then restore chat: the
    transcript viewer and every page of text. It scrolls with the arrows, PgUp, PgDn, Home and
    End and closes with the keymap's transcript:exit keys (q, Esc, Ctrl+C) and the keys of
    the `close` actions (the key that opened it); `toggle` is called by
    transcript:toggleShowAll; `end`: open at the end of the text, and stay there while it
    grows; ? shows the keys."""
    found = keymap or _map()
    cache = {"key": None, "lines": [""], "text": ""}
    state = {"at": 0, "end": end, "help": False}

    def lines():
        value = str(text() if callable(text) else text)
        width = max(1, app.output.get_size().columns)
        if cache["key"] != (value, width):
            console = Console(width=width, color_system=None)
            cache["lines"] = [line.plain for line in Text(value).wrap(console, width, overflow="fold")] or [""]
            cache["text"] = "\n".join(cache["lines"])
            cache["key"] = (value, width)
        state["at"] = len(cache["lines"]) - 1 if state["end"] else min(state["at"], len(cache["lines"]) - 1)
        return cache["lines"]

    def move(step):
        last = len(lines()) - 1
        state["at"] = max(0, min(state["at"] + step, last))
        state["end"] = end and state["at"] >= last

    def leave(event):
        event.app.exit()

    def toggled(event):
        if toggle is not None:
            toggle()
            cache["key"] = None

    bound = _bound("Transcript", {"transcript:exit": leave, "transcript:toggleShowAll": toggled}, leave)
    for action in close:
        for chord in found.bindings["Global"]:
            if found.bindings["Global"][chord] == action:
                bound.add(*[key for stroke in chord for key in keyboard.keys(stroke)])(leave)
    page = lambda event: max(1, event.app.output.get_size().rows - 3)  # noqa: E731
    bound.add("up")(lambda event: move(-1))
    bound.add("down")(lambda event: move(1))
    bound.add("pageup")(lambda event: move(-page(event)))
    bound.add("pagedown")(lambda event: move(page(event)))
    bound.add("home")(lambda event: move(-len(lines())))
    bound.add("end")(lambda event: (move(len(lines())), state.update(end=end)))
    bound.add("?")(lambda event: state.update(help=not state["help"]))

    buffer = Buffer(read_only=True)

    def update(app):
        lines()
        if buffer.text != cache["text"]:
            buffer.set_document(Document(cache["text"]), bypass_readonly=True)
        buffer.cursor_position = buffer.document.translate_row_col_to_index(state["at"], 0)

    def foot():
        exits = " ".join(found.of("transcript:exit")) or "ctrl+c"
        more = t("list", "show all", key=found.key('transcript:toggleShowAll')) if toggle is not None and \
            found.key("transcript:toggleShowAll") else ""
        return [("class:dim", t("list", "read hint", more=more, exits=exits))]

    body = Window(BufferControl(buffer), wrap_lines=False)
    app = Application(Layout(HSplit([
        Window(FormattedTextControl([("class:title", title)]), height=1), body,
        ConditionalContainer(Window(FormattedTextControl(lambda: [("class:dim", _keys_of(
            "Transcript", ("transcript:exit", *(("transcript:toggleShowAll",) if toggle is not None else ()))))]),
            dont_extend_height=True), Condition(lambda: state["help"])),
        Window(FormattedTextControl(foot), height=1)])), key_bindings=bound, style=STYLE, full_screen=True,
        refresh_interval=0.25 if (callable(text) if live is None else live) else None, before_render=update)
    await app.run_async()


async def tabs(title: str, pages: list) -> None:
    """Pages of text under one title, as Claude Code's help has its tabs: `pages` is
    [(name, lines)]; ← → or Tab changes the page, the arrows scroll it, Esc closes."""
    state = {"page": 0, "at": 0}

    def head():
        out = [("class:title", title + "  ")]
        for index, (name, _) in enumerate(pages):
            out += [("class:selected" if index == state["page"] else "class:dim", f" {name} "), ("", " ")]
        return out

    def body():
        return "\n".join(pages[state["page"]][1])

    def turn(step):
        state.update(page=(state["page"] + step) % len(pages), at=0)

    def move(step):
        state["at"] = max(0, min(state["at"] + step, len(pages[state["page"]][1]) - 1))

    def close(event):
        event.app.exit()

    page = lambda event: max(1, event.app.output.get_size().rows - 4)  # noqa: E731
    bound = _bound("Select", {
        "select:previous": lambda event: move(-1), "select:next": lambda event: move(1),
        "select:pageUp": lambda event: move(-page(event)), "select:pageDown": lambda event: move(page(event)),
        "select:first": lambda event: move(-10 ** 6), "select:last": lambda event: move(10 ** 6),
        "select:cancel": close, "select:accept": close}, close)
    bound.add("left")(lambda event: turn(-1))
    bound.add("s-tab")(lambda event: turn(-1))
    bound.add("right")(lambda event: turn(1))
    bound.add("tab")(lambda event: turn(1))
    bound.add("q")(close)
    app = Application(Layout(HSplit([
        Window(FormattedTextControl(head), height=1), Window(height=1, char="─", style="class:dim"),
        Window(FormattedTextControl(body, focusable=True, get_cursor_position=lambda: Point(0, state["at"])),
               wrap_lines=True),
        Window(FormattedTextControl([("class:dim", t("list", "tabs hint"))]), height=1)])),
        key_bindings=bound, style=STYLE, full_screen=True)
    await app.run_async()


# A dismissed mutation still runs in its host/thread; it has no UI owner afterward.
_DISMISSED = object()


async def working(title: str, function, *, cancellable=False, dismissible=False):
    """Run off the UI loop. Read waits can be cancelled; mutation waits can be left.

    Returns (result, error), or (_DISMISSED, None) when the operation keeps running.
    """
    said, done = [], {}
    closed, lock = threading.Event(), threading.Lock()

    def log(message):
        with lock:
            if not closed.is_set():
                said.append(str(message))

    def finish():
        if not closed.is_set() and app.is_running:
            app.exit()

    def run():
        try:
            result, error = function(log), None
        except Exception as problem:
            result, error = None, problem
        with lock:
            if closed.is_set():
                return
            done.update(result=result, error=error)
        if app.is_running:
            app.loop.call_soon_threadsafe(finish)

    keys = KeyBindings()

    if cancellable or dismissible:
        @keys.add("escape", eager=True)
        @keys.add("c-c")
        def _(event):
            with lock:
                closed.set()
                if dismissible:
                    done["dismissed"] = True
                else:
                    done["error"] = InterruptedError(t("wait", "stopped"))
            event.app.exit()

    hint = t("wait", "leave") if dismissible else t("wait", "cancel") if cancellable else ""
    app = Application(Layout(HSplit([Window(FormattedTextControl([("class:title", f"{title}…{hint}")]), height=1),
                                     Window(FormattedTextControl(lambda: "\n".join(said[-40:])), wrap_lines=True)])),
                      style=STYLE, key_bindings=keys, full_screen=True, refresh_interval=0.3)
    app.pre_run_callables.append(lambda: threading.Thread(target=run, daemon=True).start())
    try:
        await app.run_async()
    finally:
        closed.set()
    if done.get("dismissed"):
        return _DISMISSED, None
    return done.get("result"), done.get("error")


async def _load(title, function):
    value, error = await working(title, lambda log: function(), cancellable=True)
    if error:
        raise error
    return value


async def packages_view(host) -> list[str]:
    """The installed packages and the registry's, each with what it provides; Enter on one
    shows all of it and what can be done: install, update, turn on or off, remove (asked
    first). Returns what changed."""
    from urllib.parse import quote

    from ..packages import activate
    from ..packages.describe import COLUMNS, describe, rows

    # A previous dismissed host mutation may have completed since this view closed.
    await asyncio.to_thread(activate)
    changed, registry = [], False
    while True:
        # The registry may be read over the network: on a thread, as installing is.
        payload = await _load(t("wait", "packages"), lambda: host.get("/api/app/packages/search?q=") if registry
                              else host.get("/api/app/packages"))
        problem = payload.get("error")
        found, which = payload.get("results" if registry else "packages", []), "available" if registry else "installed"
        table = rows(found, which, 40)
        columns = [column for column in COLUMNS[which] if any(row[column] for row in table)]
        widths = {column: min(max([formats.cells(word("module fact", column)), *(formats.cells(row[column]) for row in table)]), 40) for column in columns}
        lines = ["↔ " + (t("packages", "show installed") if registry else t("packages", "show registry"))] + [
            "  ".join(formats.fit(row[column], widths[column]) for column in columns)
            for row in table]
        heading = "  " + "  ".join(formats.fit(word("module fact", column), widths[column]) for column in columns)
        picked = await choose(t("packages", "registry title" if registry else "installed title"), lines, text=f"{problem}" if problem else heading if found else "")
        if picked is None:
            return changed
        if picked == 0:
            registry = not registry
            continue
        row = found[picked - 1]
        try:
            info = await _load(t("wait", "packages"), lambda: host.get("/api/app/packages/info?name=" + quote(row["name"])))
            about = "\n".join(describe(info)["lines"])
        except Exception as error:
            about = f"{row['name']}: {error}"
        if registry:
            actions = ["update", "remove"] if row.get("installed") else ["install"]
        else:
            actions = ["update", "turn off" if row.get("enabled") else "turn on", "remove"]
        action = await choose(row["name"], [*(t("packages", one) for one in actions), t("approval", "back")], text=about)
        if action is None or action == len(actions):
            continue
        action = actions[action]
        name = row["name"]
        said = {"action": t("packages", action), "name": name}
        if action in ("install", "remove") and not await confirm(t("packages", "sure", **said) + (t("packages", "goes with it") if action == "remove" else "")):
            continue
        if action.startswith("turn"):
            calls = lambda log: host.post("/api/app/packages/enable", {"name": name, "on": action.endswith("on")}, timeout=3600)  # noqa: E731
        else:
            body = {"source": name} if action == "install" else {"names": [name]} if action == "update" else {"name": name}
            calls = lambda log: host.post("/api/app/packages/" + action, body, timeout=3600)  # noqa: E731
        result, error = await working(t("packages", "doing", **said), calls, dismissible=True)
        if result is _DISMISSED:
            return [*changed, t("packages", "check later")]
        if not error and result and result.get("needs_trust"):
            # Non-registry sources require a separate explicit trust decision.
            if await confirm(t("packages", "trust"), "\n".join(str(row) for row in result["found"])):
                result, error = await working(t("packages", "installing", name=name), lambda log: host.post(
                    "/api/app/packages/install", {"source": name, "trust": True}, timeout=3600), dismissible=True)
                if result is _DISMISSED:
                    return [*changed, t("packages", "check later")]
            else:
                continue
        if not error:
            await asyncio.to_thread(activate)
        changed.append(t("packages", "failed because", **said, error=error) if error else t("packages", "done", **said))
        if error:
            await read(t("packages", "failed", **said), str(error))


async def library_view(memory=None) -> None:
    """What the agent remembers: this conversation's memory (`memory`: a call that gives its
    rows, runtime/task/context.py) and the libraries; Enter on one lists its entries as every
    frontend shows them, Enter on an entry shows it."""
    from pathlib import Path

    from harness.runtime.learning import learner
    from harness.core.memory import COLUMNS, rows as memory_rows

    while True:
        found = await _load(t("wait", "libraries"), learner.libraries)
        lines = [t("library", "row", name=f"{row['name']:<28}", entries=f"{row['entries']:>4}", version=row['version'][:12]) for row in found]
        picked = await choose(t("library", "title"),
                              ([t("library", "this")] if memory else []) + lines,
                              text="" if found or memory else t("library", "none"))
        if picked is None:
            return
        if memory and picked == 0:
            title, load = t("library", "this"), memory
        else:
            row = found[picked - (1 if memory else 0)]
            title, load = t("library", "one", name=row['name'], version=row['version'][:12]), \
                (lambda directory=Path(row["directory"]): memory_rows(library=directory))
        while True:
            entries = await _load(t("wait", "memory"), load)
            at = await choose(title, ["  ".join(formats.fit(cell, 12) for cell in row["cells"][:7]) for row in entries],
                              hint=hint_of("read", move=False, filter=True))
            if at is None:
                break
            row = entries[at]
            from json import dumps

            details = [f"{t('memory', column)}: {cell}" for column, cell in zip(COLUMNS, row["cells"][:-1])]
            if row.get("summary"):
                details.append(t("library", "summary", summary=row['summary']))
            if row.get("history"):
                details.append(t("library", "history") + dumps(row["history"], ensure_ascii=False, indent=2))
            await read(f"{row['scope']} {row['kind']} {row['name'] or row['id']}",
                       "\n".join([row["text"] or "", "", *details]))


async def _rules(row, spec) -> list | None:
    """Remove a rule or add one with all of the scopes that must match."""
    from ..settings import SCHEMA

    rules = list(row["value"] or [])
    section_schema = SCHEMA.get(row["section"]) or {}
    levels = list(getattr(section_schema.get("level"), "bounds", None) or ())
    picked = await choose(row["title"], [_rule(rule) for rule in rules] + [t("rules", "add")], text=row["hint"],
                          hint=hint_of("remove", move=False))
    if picked is None:
        return None
    if picked < len(rules):
        return rules[:picked] + rules[picked + 1:]
    level = await choose(t("rules", "level"), levels) if levels else None
    if level is None:
        return None
    rule = {"level": levels[level]}
    fields = {**(getattr(spec, "fields", None) or {}), **(getattr(spec, "fields_when", None) or {}).get(rule["level"], {})}
    while True:
        names = list(fields)
        labels = [f"{name}: {rule[name]}" if name in rule else name for name in names]
        field = await choose(t("rules", "about"), [*labels, t("rules", "save")], current=len(names) if len(rule) > 1 else 0)
        if field is None:
            return None
        if field == len(names):
            return rules + [rule]
        name = names[field]
        kind = fields[name]
        if isinstance(kind, (list, tuple)):
            chosen = await choose(name, list(kind))
            if chosen is not None:
                rule[name] = kind[chosen]
        else:
            value = await ask(name, str(rule.get(name, "")))
            if value:
                rule[name] = float(value) if kind == "float" else value
            elif value == "":
                rule.pop(name, None)


def _rule(rule: dict) -> str:
    return f"{rule.get('level', '?'):<18} " + ", ".join(f"{key} {value}" for key, value in rule.items() if key != "level")


def timeline_lines(lanes, width: int, seconds: float | None = None) -> list:
    """The timeline as formatted lines: an axis with the times at its ends, then each lane's
    name and its bars (core/lanes.rows), no other text."""
    if lanes.t0 is None:
        return [("class:dim", t("answer", "empty"))]
    now = lanes.now(time.time())
    start = lanes.t0 if seconds is None else max(lanes.t0, now - seconds)
    start = min(start, now - 1.0)
    cells = max(width - LABEL - 1, 10)
    left, right = formats.clock(start - lanes.t0), formats.clock(now - lanes.t0)
    axis = "├" + "─" * (cells - 2) + "┤"
    out = [("", " " * (LABEL + 1)), ("class:dim", left + formats.fit(right, cells - formats.cells(left), right=True)), ("", "\n"),
           ("", " " * (LABEL + 1)), ("class:dim", axis), ("", "\n")]
    for row in timeline_rows.rows(lanes, start, now, cells, now):
        lane = row["lane"]
        style = "class:error" if lane.get("status") == "failed" else "class:dim" if lane.get("end") is not None else ""
        out += [(style, f"{formats.fit(row['label'], LABEL)} "),
                (f"class:lane.{lane['kind'] if lane['kind'] in LANE_KINDS else 'other'}", row["cells"]), ("", "\n")]
    return out


LANE_KINDS = ("model", "verifier", "program", "agent", "env")


async def timeline_view(lanes, feed=None) -> None:
    """`lanes` full screen, drawn again twice a second (`feed()` first adds what came);
    + and - zoom, 0 shows the whole run, Esc, q or Ctrl+T close."""
    window = {"seconds": None, "at": 0, "count": 1}

    def close(event):
        event.app.exit()

    def move(step):
        window["at"] = max(0, min(window["at"] + step, window["count"] - 1))

    page = lambda event: max(1, event.app.output.get_size().rows - 3)  # noqa: E731
    bound = _bound("Select", {
        "select:previous": lambda event: move(-1), "select:next": lambda event: move(1),
        "select:pageUp": lambda event: move(-page(event)), "select:pageDown": lambda event: move(page(event)),
        "select:first": lambda event: move(-window["count"]), "select:last": lambda event: move(window["count"]),
        "select:cancel": close}, close)
    bound.add("q")(close)
    for chord, action in _map().bindings["Global"].items():
        if action == "app:toggleTimeline":
            bound.add(*[key for stroke in chord for key in keyboard.keys(stroke)])(close)

    @bound.add("+")
    @bound.add("=")
    def _(event):
        whole = lanes.now(time.time()) - (lanes.t0 or 0)
        window["seconds"] = max(5.0, (window["seconds"] or whole) / 2)

    @bound.add("-")
    def _(event):
        window["seconds"] = window["seconds"] and window["seconds"] * 2

    @bound.add("0")
    def _(event):
        window["seconds"] = None

    def draw():
        if feed is not None:
            feed()
        lines = timeline_lines(lanes, app.output.get_size().columns, window["seconds"])
        window["count"] = 1 + sum(text.count("\n") for _, text in lines)
        return lines

    app = Application(Layout(HSplit([
        Window(FormattedTextControl([("class:title", t("list", "timeline"))]), height=1),
        Window(FormattedTextControl(draw, get_cursor_position=lambda: Point(0, window["at"])), wrap_lines=False),
        Window(FormattedTextControl([("class:dim", t("list", "timeline hint"))]), height=1)])),
        key_bindings=bound, style=STYLE, full_screen=True, refresh_interval=0.5)
    await app.run_async()


def follow_timeline(directory) -> int:
    """harness timeline RUN in a terminal: the episode in `directory` followed while it is written."""
    import asyncio

    from ..core.episodes import Follow

    lanes, follow = timeline_lanes.Lanes(), Follow(directory)

    def feed():
        for record in follow.next():
            lanes.add(record)

    asyncio.run(timeline_view(lanes, feed))
    return 0
