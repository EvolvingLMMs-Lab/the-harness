"""The terminal chat on an agent identity's conversations (the agent package's /api/agent routes on
the session host), so the terminal shows the same ones as the app, the command line and Python:

    AgentChat        one conversation of the identity shaped as the chat's conversation:
                     records(stop) follows it, send() says something in it, stop() stops what goes
                     on for it. What came in its other conversations is told in "notice" records.
                     What goes on is told in records of their own: "live_now" (what it does now),
                     "waiting_now" (the messages that wait until it goes on), "agent_state" and
                     "meta_now" (the model), "requests_now" what the identity requests of the person
                     (requests.py), and "request" one that was answered. With `about`, the path of a
                     workspace, it is the window of that one: the messages of the main conversation
                     about it and, in "command" records, what was executed there; what is said is
                     about it.
    lines(record)    a record as styled lines
    details(records) the records in full, for the transcript viewer

The person at a frontend has a conversation with an identity, MAIN, and the branches that begin from
messages of it (BRANCH and the id of a message, before something is said in one). The others are those
on connected platforms: they are read here, and nothing is said in them.

Its full-screen views are modules of their own: world.py, calendar.py, usage.py, connectors.py,
settings.py.

Fixed text is English; what was said is shown as it was said."""
import base64
from contextlib import nullcontext
from http.client import IncompleteRead
import json
import mimetypes
from pathlib import Path
import queue as queue_mod
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode

from ..core.http import Preempted, RequestCancellation, open_url, read_sse
from .. import workspaces
from ..problems import Problem
from . import requests

MAIN = "main"
BRANCH = "branch:"
NOT_SENT = "not sent"
# How many records of its history a conversation shows when it is opened.
HISTORY = 40
# How many commands of a workspace, and how many lines of an output are shown among the messages.
COMMANDS = 20
OUTPUT_LINES = 6
# Seconds between two reads of the conversation where its stream cannot be followed: POLL when
# nothing happens, FAST while it works.
POLL = 0.5
FAST = 0.25
LOOK = 2.0
SSE_TIMEOUT = 25.0
RETRY_SECONDS = 0.2
RETRY_LIMIT = 2.0
_UNSET = object()


class Client:
    """The identity's /api/agent routes on the host."""

    def __init__(self, host, identity: str):
        self.host, self.identity = host, identity

    def get(self, name, **query):
        given = {key: value for key, value in {"identity": self.identity, **query}.items() if value not in (None, "")}
        return self.host.get(f"/api/agent/{name}?{urlencode(given)}")

    def post(self, name, body=None):
        return self.host.post(f"/api/agent/{name}", {"identity": self.identity, **(body or {})})


def _live(answer: dict):
    """What it does now, from an answer of `chat` or `stream`: None when it does nothing."""
    found = answer.get("live")
    if not isinstance(found, dict):
        return None
    step = found.get("step")
    return {"job": found.get("job"), "text": str(found.get("text") or ""), "reasoning": str(found.get("reasoning") or ""),
            "since": found.get("since"), "step": dict(step) if isinstance(step, dict) else None}


class AgentChat:
    """One conversation of an identity, as the terminal chat's conversation."""

    run = None
    directory = None
    session = None

    def __init__(self, host, identity: dict, chat: str = MAIN, title: str | None = None, about: str | None = None,
                 files=()):
        self.host, self.identity, self.chat, self.about = host, identity, chat, about
        self.at = {"chat": chat, **({"about": about} if about else {})}  # which messages, as the routes take it
        self.commands = {}  # of the workspace: the state of each command that was shown, by its number
        self.client = Client(host, identity["id"])
        self.title = title or ("Main conversation" if chat == MAIN else chat)
        self.model = None
        self.effort = None
        self.model_options = None
        self.meta = {}
        self.status = "IDLE"
        self.stopping = False
        self.life = {}
        self.agent = {}
        self.live = None  # what it does now
        self.waiting = []  # the messages that wait until it goes on
        self.consent = {}  # what the person decides on, as the host gave it last
        self.answered = None  # of the requests that were answered, what became of the command of each; None before the first look
        self.failed = None  # the time of the last decision that did not enter on resume and was told; None before the first look
        self.told = []  # the requests that the last "requests_now" was about
        self.look_now = False
        self.wake = threading.Event()
        self.files = list(files)  # of the message that a branch begins from: they go with the first that is sent
        self._streaming = None  # what ends the connection of the stream

    @property
    def read_only(self) -> bool:
        return self.chat != MAIN and not self.is_branch

    @property
    def is_branch(self) -> bool:
        return self.chat.startswith(BRANCH) or self.meta.get("kind") == "branch"

    def describe(self):
        self.life = self.client.get("life")
        return self.life

    def _sync_meta(self, meta) -> bool:
        if not isinstance(meta, dict):
            return False
        options = meta.get("model_options")
        now = (str(not self.about and meta.get("title") or self.title), meta.get("model"), meta.get("effort"),
               dict(options) if isinstance(options, dict) and options else None)
        changed = now != (self.title, self.model, self.effort, self.model_options)
        self.title, self.model, self.effort, self.model_options = now
        self.meta = dict(meta)
        return changed

    # Following it.

    def records(self, stop):
        """Its last HISTORY records, then what comes, as the host streams it (read again and
        again where the host cannot be streamed from). What is new elsewhere is looked at
        every LOOK seconds."""
        answer = self.client.get("chat", **self.at, limit=HISTORY)
        rows = answer["records"]
        self.meta = dict(answer.get("meta") or {})
        cursor = [max(int(answer.get("newest_seq") or 0), max((int(row.get("seq") or 0) for row in rows), default=0))]
        if cursor[0]:
            self._opened(cursor[0])
        since = rows[0].get("time", 0) if rows and answer.get("has_more") else 0
        between = sorted([*self._commands(), *self._answered_before()], key=lambda one: one["time"])
        shown = _by_time([self._row(row) for row in rows], [one for one in between if one["time"] >= since])
        for row in self._with_branch(shown, answer.get("has_more")):
            yield {**row, "history": True}
        yield from self._did_not_enter()
        yield from self._requested()
        yield from self._goes_on(answer)
        others, looked = {}, 0.0
        events, gone = queue_mod.Queue(), threading.Event()
        cancellation = self._streaming = [None]
        streamed = self._can_stream()
        if streamed:
            threading.Thread(target=self._read_stream, args=(cursor, events, stop, gone, cancellation), daemon=True).start()
        try:
            while not stop.is_set():
                if self.look_now or time.monotonic() - looked >= LOOK:
                    looked, self.look_now = time.monotonic(), False
                    yield from self._look(others)
                if streamed:
                    try:
                        payload = events.get(timeout=0.05)
                    except queue_mod.Empty:
                        continue
                    if payload is None:
                        streamed = False
                    else:
                        yield from self._apply(payload, cursor)
                    continue
                yield from self._apply(self.client.get("chat", **self.at, after=cursor[0]), cursor)
                self.wake.wait(FAST if self.status == "RUNNING" or self.live else POLL)
                self.wake.clear()
        finally:
            gone.set()
            if cancellation[0] is not None:
                cancellation[0].cancel()

    def _with_branch(self, rows: list, more=False) -> list:
        """The records with a line before the first that was said in the branch itself, which says what that is from."""
        if (branched := self.meta.get("branched")) is None:
            return rows
        at = next((place for place, row in enumerate(rows) if (row.get("seq") or 0) > branched["after"]), len(rows))
        line = {"event": "notice", "agent_chat": self.chat, "text": f"Branched from {branched['title']}"}
        return rows if more and at == 0 else [*rows[:at], line, *rows[at:]]

    def _can_stream(self) -> bool:
        return callable(getattr(self.host, "stream", None)) or bool(getattr(self.host, "url", None) and
                                                                    getattr(self.host, "token", None))

    def _open_stream(self, after: int, cancellation):
        path = "/api/agent/stream?" + urlencode({"identity": self.identity["id"], **self.at, "after": int(after)})
        custom = getattr(self.host, "stream", None)
        if callable(custom):
            return custom(path)
        return open_url(f"{str(self.host.url).rstrip('/')}{path}", headers={"X-Session-API-Key": str(self.host.token)},
                        timeout=SSE_TIMEOUT, cancellation=cancellation)

    def _read_stream(self, cursor: list, events, stop, gone, cancellation: list):
        """Put what the host streams into `events`, connecting again when the connection ends;
        None when there is no such stream: the read that follows says why."""
        delay = RETRY_SECONDS
        while not stop.is_set() and not gone.is_set():
            cancellation[0] = cancel = RequestCancellation()
            try:
                stream = self._open_stream(cursor[0], cancel)
                with stream if hasattr(stream, "__enter__") else nullcontext(stream) as response:
                    for event, data in read_sse(response):
                        if stop.is_set() or gone.is_set():
                            return
                        delay = RETRY_SECONDS
                        if event == "chat" and data:
                            events.put(json.loads(data))
            except HTTPError as error:
                if error.code == 404:
                    events.put(None)
                    return
            except (Problem, OSError, IncompleteRead, Preempted, ValueError):
                pass
            if stop.is_set() or gone.wait(delay):
                return
            delay = min(delay * 2, RETRY_LIMIT)

    def _apply(self, payload: dict, cursor: list):
        """What an answer of `chat` or `stream` says, as records: the new messages, one that was
        not sent after all, and what goes on."""
        meta = payload.get("meta")
        if cursor[0] and isinstance(meta, dict):  # messages that were put before those on the screen are not said now
            cursor[0] += int(meta.get("earlier") or 0) - int(self.meta.get("earlier") or 0)
            self.meta["earlier"] = meta.get("earlier")
        before = cursor[0]
        yield from self._over()
        yield from self._look_at_requests()
        for row in payload.get("records") or ():
            seq = int(row.get("seq") or 0)
            if not seq or seq > cursor[0]:
                cursor[0] = max(cursor[0], seq)
                yield self._row(row)
            elif row.get("state") == NOT_SENT:
                yield {"event": "notice", "agent_chat": self.chat, "text": f"— {_not_sent(row)}: {_text(row.get('text'), 80)}",
                       "style": "red"}
        if cursor[0] > before:
            self._opened(cursor[0])  # it is on the screen: read
        yield from self._goes_on(payload)

    def _goes_on(self, payload: dict):
        if self._sync_meta(payload.get("meta")):
            yield {"event": "meta_now", "meta": dict(self.meta), "agent_chat": self.chat}
        if (now := _live(payload)) != self.live:
            self.live = now
            yield {"event": "live_now", "live": now, "agent_chat": self.chat}
        if (waiting := list(payload.get("waiting") or ())) != self.waiting:
            self.waiting = waiting
            yield {"event": "waiting_now", "waiting": waiting, "agent_chat": self.chat}
        if "state" in payload:
            self.life = {**self.life, "state": payload["state"], "problem": payload.get("problem")}
        status, stopping = "RUNNING" if payload.get("busy") else "IDLE", bool(payload.get("busy") and payload.get("stopping"))
        if (status, stopping) != (self.status, self.stopping):
            self.status, self.stopping = status, stopping
            yield {"event": "agent_state", "status": status, "stopping": stopping, "agent_chat": self.chat}

    def _row(self, row: dict) -> dict:
        """A message; in the window of a workspace nothing says that it is about that."""
        return {**{name: value for name, value in row.items() if name != "about" or not self.about}, "agent_chat": self.chat}

    # The commands of the workspace.

    def _commands(self) -> list[dict]:
        """The last commands as records, those that are over with their output."""
        if not self.about:
            return []
        found = self.client.get("workspaces", workspace=self.about, limit=COMMANDS)["workspace"]["commands"]
        self.commands = {one["number"]: one["state"] for one in found}
        return [self._command(one) for one in found]

    def _command(self, one: dict) -> dict:
        if one["state"] != "started":
            one = self.client.get("workspaces", workspace=self.about, number=one["number"])["command"]
        return {**one, "event": "command", "agent_chat": self.chat}

    def _over(self):
        """The commands that are over since the last look."""
        if not self.about:
            return
        try:
            found = self.client.get("workspaces", workspace=self.about, limit=COMMANDS)["workspace"]["commands"]
        except Problem:  # looked at again
            return
        for one in found:
            if one["state"] != "started" and self.commands.get(one["number"], "started") == "started":
                self.commands[one["number"]] = one["state"]
                yield self._command(one)

    # What the identity requests of the person: in the window of a workspace what is to be executed there, in the main conversation all, and in
    # one that is only read none.

    def _here(self, one: dict) -> bool:
        return not self.read_only and (not self.about or one["object"] == self.about)

    def _read_requests(self) -> bool:
        try:
            found = self.client.get("consent")
        except Exception:  # noqa: BLE001 - looked at again
            return False
        self.consent = found if isinstance(found, dict) else {}
        return True

    def _answers(self) -> list[dict]:
        return [one for one in self.consent.get("answered") or () if self._here(one)]

    def _answer(self, one: dict) -> dict:
        """A request that was answered, or once it is over the command that was executed for it, as a record."""
        command, record = one.get("command"), {**one, "event": "request", "time": one["answered"], "agent_chat": self.chat}
        if command is None or command["state"] == "started":
            return record
        try:
            done = self.client.get("workspaces", workspace=one["object"], number=command["number"])["command"]
        except Problem:  # it is not known any more
            return record
        return {**done, "event": "command", "answer": one["state"], "agent_chat": self.chat}

    def _answered_before(self) -> list[dict]:
        """The last requests that were answered. The window of a workspace has the commands of those that were allowed already."""
        if not self._read_requests():
            return []
        found = self._answers()
        self.answered = {requests.key(one): (one.get("command") or {}).get("state") for one in found}
        return [self._answer(one) for one in found[-COMMANDS:] if not self.about or one.get("command") is None]

    def _look_at_requests(self):
        if not self._read_requests():
            return
        known, self.answered = self.answered, {requests.key(one): (one.get("command") or {}).get("state") for one in self._answers()}
        for one in self._answers() if known is not None else ():
            at, state = requests.key(one), self.answered[requests.key(one)]
            if at not in known:
                yield {**one, "event": "request", "time": one["answered"], "agent_chat": self.chat}
            if state not in (None, "started") and known.get(at, "started") == "started" and not self.about:
                yield self._answer(one)
        yield from self._did_not_enter()
        yield from self._requested()

    def _did_not_enter(self):
        """What was decided while the identity was stopped and did not enter when it went on."""
        failures = self.consent.get("not_entered") or []
        new = [one for one in failures if self.failed is not None and one["time"] > self.failed]
        self.failed = max([self.failed or 0.0, *(one["time"] for one in failures)])
        for one in new:
            yield {"event": "notice", "agent_chat": self.chat, "text": f"— {one['kind']}: {requests.reason(one['reason'])}", "style": "red"}

    def _requested(self):
        waits = requests.unanswered(self.consent)
        here = [one for one in waits if self._here(one)]
        if waits == self.told:
            return
        self.told = waits
        yield {"event": "requests_now", "requests": here, "elsewhere": len(waits) - len(here), "agent_chat": self.chat}

    def decide(self, path: str, kind: str, content: dict) -> dict:
        """The person decides something, one of the kinds of the host's `consent`. What it gives, with `entered`, `waits` and the `reason`."""
        answer = self.client.post("consent", {"object": path, "kind": kind, "content": content})
        self.look_now = True
        self.nudge()
        return answer

    def _opened(self, through: int) -> None:
        """What is on the screen is read, through message `through`. The window of a workspace leaves out those that are about something else."""
        if self.about:
            return
        try:
            self.client.post("opened", {"chat": self.chat, "through": through})
        except Exception:  # noqa: BLE001 - the count is a convenience; the chat goes on
            pass

    def _look(self, others: dict):
        """How the identity is, and what came in its other conversations since the last look
        (at the first: what is new there). `others`: when each of them last changed."""
        try:
            self.life = self.client.get("life")
            listed = [row for row in self.client.get("chats")["chats"] if row["chat"] != self.chat]
        except Exception:  # noqa: BLE001 - looked at again
            return
        yield from self._over()
        yield from self._look_at_requests()
        first = not others
        if first:
            new = [f"{row['title']} {row['unread']} new" for row in listed if row.get("unread")]
            if new:
                yield {"event": "notice", "agent_chat": self.chat, "text": " · ".join(new[:4]) + " · /sessions"}
        else:
            for row in listed:
                if row.get("updated") != others.get(row["chat"]) and row.get("unread"):
                    yield {"event": "notice", "agent_chat": self.chat, "text": f"{row['title']}: {_text(row.get('preview'), 100)}"}
        others.clear()
        others.update({row["chat"]: row.get("updated") for row in listed} | {self.chat: None})

    def nudge(self):
        """Read it again now (something was just said or changed)."""
        self.wake.set()

    def transcript_records(self) -> list[dict]:
        """All its records, for the transcript."""
        found = [self._answer(one) for one in self._answers() if not self.about or one.get("command") is None] if self._read_requests() else []
        return self._with_branch(_by_time([self._row(row) for row in self.client.get("chat", **self.at, all=1)["records"]],
                                          sorted([*self._commands(), *found], key=lambda one: one["time"])))

    # What the person does.

    def send(self, text, files=()):
        uploaded = [{"type": "resource_link", "uri": f"attachment:{one['id']}", "name": one["name"]} for one in self.files]
        for raw in files or ():
            path = Path(str(raw)).expanduser()
            if not path.is_file():
                raise Problem(f"attachment not found: {path}", "check the file path and try again",
                              code="attachment_missing")
            try:
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            except OSError as error:
                raise Problem(f"could not read attachment {path.name}: {error}",
                              "check file permissions and try again", code="attachment_read") from None
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            try:
                kept = self.client.post("attach", {"chat": self.chat, "name": path.name, "type": mime, "data": encoded})
            except Problem:
                raise
            except Exception as error:
                raise Problem(f"failed to upload attachment {path.name}: {error}",
                              "try sending again", code="attachment_upload") from None
            uploaded.append({"type": "resource_link", "uri": kept["uri"], "name": kept["name"]})
        said = [{"type": "text", "text": text}] if text.strip() else []
        answer = self.client.post("say", {**self.at, "content": [*said, *uploaded]})
        self.files = []
        if self.chat.startswith(BRANCH) and answer.get("chat"):  # it is there now
            self.chat = answer["chat"]
            self.at = {"chat": self.chat}
            if self._streaming and self._streaming[0] is not None:
                self._streaming[0].cancel()  # and is followed from here
        self.nudge()
        return answer

    def last_message(self) -> dict | None:
        """The last message, None if there is none."""
        return next(iter(self.client.get("chat", **self.at, limit=1)["records"]), None)

    def stop(self) -> bool:
        """Stop what goes on for it; whether anything did."""
        answer = self.client.post("stop", self.at)
        self.nudge()
        return bool(answer.get("stopped"))

    def set_model(self, model=_UNSET, *, reasoning_effort=_UNSET, effort=_UNSET, model_options=_UNSET):
        """The entry of the model list the identity uses from now on, its effort and its options."""
        next_model = self.model if model is _UNSET else (model or None)
        if effort is not _UNSET:
            next_effort = effort or None
        elif reasoning_effort is not _UNSET:
            next_effort = reasoning_effort or None
        else:
            next_effort = self.effort
        next_options = self.model_options if model_options is _UNSET else (dict(model_options) if model_options else None)
        answer = self.client.post("chats", {"action": "model", "model": next_model, "effort": next_effort,
                                            **({"model_options": next_options} if next_options else {})})
        self.model, self.effort, self.model_options = next_model, next_effort, next_options
        self.meta = {**self.meta, "model": next_model, "effort": next_effort, "model_options": next_options}
        self.nudge()
        return answer


def listed(rows: list) -> list[tuple[dict, str]]:
    """The conversations as they are listed, each with its name: the branches under the main one, without those that are not to be shown."""
    branches = [row for row in rows if row.get("kind") == "branch"]
    return [one for row in rows if row not in branches for one in (
        (row, str(row["title"])), *(((branch, f"  {branch['title']}") for branch in branches if not branch.get("hidden")) if row["chat"] == MAIN else ()))]


def _text(value, limit=160) -> str:
    return " ".join(str(value or "").split())[:limit]


def _by_time(messages: list, commands: list) -> list:
    """The messages in the order they have, each command before the first that is later."""
    out, left = [], list(commands)
    for row in messages:
        while left and left[0]["time"] < (row.get("time") or 0):
            out.append(left.pop(0))
        out.append(row)
    return out + left


def became(command: dict) -> str:
    """What became of a command, in a word."""
    state = command["state"]
    return f"by {command['by']}" if command.get("by") else "running" if state == "started" else f"exit {command['exit_code']}" if state == "ended" else state


def _command_lines(record, limit=OUTPUT_LINES) -> list:
    """A command, what became of it, and its output: the first lines, or with `limit` None all."""
    failed = record["state"] == "failed" or record.get("exit_code") not in (0, None)
    allowed = "allowed · " if record.get("answer") else ""
    out = [(f"$ {requests.exact(record['command'])}  · {allowed}{became(record)}", "red" if failed else "dim")]
    if record.get("reason"):
        out.append((f"  {record['reason']}", "red"))
    output = str(record.get("output") or "").rstrip().splitlines()
    shown = output if limit is None or len(output) <= limit + 1 else [*output[:limit], f"… {len(output) - limit} lines"]
    return out + [(f"  {line}", "dim") for line in shown]


def _not_sent(record) -> str:
    return NOT_SENT + (f" ({_text(record['reason'], 80)})" if record.get("reason") else "")


def file_badges(files) -> str:
    badges = []
    for item in files or ():
        label = str(item.get("name") or item.get("id") or "file")
        mime = str(item.get("mime") or item.get("type") or "")
        badges.append(f"[{'image' if mime.startswith('image/') else 'file'}: {label}]")
    return " ".join(badges)


def presence_text(life_status) -> str:
    """Peripheral ambient status line from `Life.status()` (SSOT across GUI and TUI)."""
    presence = (life_status or {}).get("presence")
    return _text(presence.get("text"), 48) if isinstance(presence, dict) else ""


def state_text(life_status) -> str:
    """Why the identity takes nothing now or its model does not execute (`state` and `problem` of `Life.status()`), "" while it runs."""
    found = life_status if isinstance(life_status, dict) else {}
    state = str(found.get("state") or "")
    if state not in ("", "running"):
        return state
    problem = found.get("problem")
    return _text(f"model error: {problem.get('error')}", 80) if isinstance(problem, dict) else ""


def spend(life) -> str:
    if not life or life.get("budget_available") is False or life.get("spent_today") is None:
        return ""
    return f"${float(life['spent_today']):.2f} today"


def lines(record) -> list:
    """A record as (text, style) lines; ("answer", text) for what the identity sent, in Markdown."""
    kind = record.get("event")
    if kind == "notice":
        text = record["text"]
        return [(text if text.startswith("—") else f"— {text}", record.get("style") or "dim")]
    if kind == "command":
        return _command_lines(record)
    if kind == "request":
        return requests.lines(record)
    if kind not in ("user", "reply"):
        return []
    text, badges = str(record.get("text") or ""), file_badges(record.get("files"))
    if str(record.get("about") or "").startswith("/App/terminal/"):
        badges = " ".join(part for part in (f"[{workspaces.name_of(record['about'])}]", badges) if part)
    if kind == "reply":
        out = [("answer", text)] + ([(f"  {badges}", "dim")] if badges else [])
    else:
        said = "  ".join(part for part in (text, badges) if part)
        out = [(f"› {said}", "bold")] if record.get("from_owner", True) else \
            [(f"◆ {record.get('name') or record.get('sender') or 'someone'}: {said}", "yellow")]
    return out + ([(f"  {_not_sent(record)}", "red")] if record.get("state") == NOT_SENT else [])


def details(records, *, live: dict | None = None) -> list:
    """The records in full for the transcript viewer, as (the person said it, lines), each with
    its time; last the reasoning of what is written now."""
    out = []

    def add(said, when, head, rest=()):
        clock = time.strftime("%H:%M:%S", time.localtime(float(when))) if when else "--:--:--"
        out.append((said, [f"{clock}  {head}", *[f"          {line}" for line in rest]]))

    for record in records:
        if record.get("event") not in ("user", "reply", "command", "request"):
            continue
        shown = []
        if record["event"] == "command":
            rest = [line for line, _ in _command_lines(record, None)]
            add(False, record.get("time"), rest[0], [line.removeprefix("  ") for line in rest[1:]])
            continue
        for text, style in lines(record):
            shown += ["reply", *style.splitlines()] if text == "answer" else text.splitlines()
        add(record["event"] == "user", record.get("time"), shown[0], shown[1:])
    reasoning = str((live or {}).get("reasoning") or "").strip()
    if reasoning:
        add(False, live.get("since"), "thinking", reasoning.splitlines())
    return out
