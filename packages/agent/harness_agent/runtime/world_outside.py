"""What an agent's world sends out: who does it, and how what became of it comes back.

A program of a component has a value sent (`harness_agent.app.exchange`), and the object it names waits to know what became
of it. `Outside` finds the performer registered for the component and the kind of the value, has it work in a thread of its
own, and answers with an external event. What nobody is registered for is answered at once with the event that says it was
not done, so no object waits for ever.

What was taken from the world is noted in a file until it is answered. It is in the folder of the world and is no object: its
numbers are those of this world, and go where the world goes. After a restart of the process what was not answered is done again,
except what may not be done twice and had begun: that is answered as interrupted.
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Container
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from harness.sdk import ssh
from harness_agent.app import NOT_SENT, exchanged
from harness_agent.app.browser import NAME as BROWSER, NOT_OPENED, OPENED
from harness_agent.app.connected import ACT
from harness_agent.app.terminal import ENDED, FAILED, NAME as TERMINAL, STARTED
from harness_agent.memory.state import read, save
from harness_agent.world import Occurred
from harness_agent.world.programs import outgoing_text, outgoing_value

_LOG = logging.getLogger(__name__)

EVERY = "*"  # in place of a component: whatever else sends something of a kind, as what participants connected does
AT_ONCE = 8  # values of one component that are worked on at the same time; the others wait their turn
# Those of these, and what is asked for by `ACT`. Of everything else it is one: messages arrive in the order they were sent, and a post or a work before its comments.
IN_NO_ORDER = (BROWSER, TERMINAL)
CLOSING = 8.0  # seconds that closing waits for what was stopped to be over
INTERRUPTED = "interrupted before it ended"


class NotDone(Exception):
    """A performer did not do what it was asked for. The text is the reason, `content` more for the answer."""

    def __init__(self, reason: str, **content: Any) -> None:
        super().__init__(reason)
        self.content = content


class Held(Occurred):
    """What became of an external event that came while the world is stopped: it enters when the world goes on (`life_world`)."""


@dataclass
class Request:
    """One value to be sent out, as a performer is given it. `id` is the same when it is given again, and no other value of any
    world has it, also after a world was begun anew and counts from 1 again."""

    number: int
    id: str
    value: dict[str, Any]
    closing: threading.Event  # the agent is being closed: stop
    begin: Callable[[], None]  # called just before what may not be done twice

    @property
    def content(self) -> dict[str, Any]:
        return self.value["content"] or {}


# Gives the kind and the content of the event that answers. Whatever it raises is the reason why it was not done.
Performer = Callable[[Request], tuple[str, dict[str, Any]]]


def not_done(value: dict[str, Any], reason: str, **more: Any) -> dict[str, Any]:
    """The event that says of a value that it was not sent, opened or executed."""
    component, content = value["component"], {"reason": reason} | more
    kind = {BROWSER: NOT_OPENED, TERMINAL: FAILED}.get(component, NOT_SENT)
    if "number" in (value["content"] or {}):
        content["number"] = value["content"]["number"]
    return exchanged(component, kind, object=value["object"], content=content)


class Outside:
    """`send` is the handler of that name of a world. `answer(event, number)` is to have the world take an external event, and
    then to call `answered`. `file` is where what is under way is noted."""

    def __init__(self, file: Path, answer: Callable[[dict[str, Any], int], None]) -> None:
        self._file, self._answer = file, answer
        self._performers: dict[tuple[str, str], tuple[Performer, bool]] = {}
        self._lock = threading.RLock()
        self._waiting: dict[str, deque[tuple[int, dict[str, Any]]]] = {}
        self._threads: dict[threading.Thread, str] = {}
        self._closing = threading.Event()
        kept = read(file, {})
        # The highest number that was taken: the world hands over in order, so what is not above it is handed over again.
        self._last: int = kept.get("last", 0)
        self._unanswered: dict[int, dict[str, Any]] = {int(number): row for number, row in kept.get("unanswered", {}).items()}
        self._left = list(self._unanswered)

    def register(self, component: str, kind: str, performer: Performer, *, repeatable: bool = True) -> None:
        """From now on `performer` does what a component sends of a kind; for `EVERY`, what those send that have none of their own. `repeatable`: it may be done again after a
        restart, when it is not known what became of it."""
        self._performers[component, kind] = performer, repeatable

    def _performer(self, value: dict[str, Any]) -> tuple[Performer, bool] | None:
        return self._performers.get((value["component"], value["kind"])) or self._performers.get((EVERY, value["kind"]))

    def _save(self) -> None:
        save(self._file, {"last": self._last, "unanswered": {str(number): row for number, row in self._unanswered.items()}})

    def send(self, number: int, value: dict[str, Any]) -> None:
        with self._lock:
            if number <= self._last:
                return
            row = {"id": uuid.uuid4().hex, "value": outgoing_text(value), "begun": False}
            self._last, self._unanswered[number] = number, row
            try:
                self._save()
            except BaseException:  # not taken: the world keeps it
                self._last = number - 1
                del self._unanswered[number]
                raise
        self._start(number, row)

    def resume(self, known: Container[int] = ()) -> None:
        """Go on with what an earlier process had taken and not answered, but for the numbers of which it is `known` what became."""
        left, self._left = self._left, []
        for number in left:
            if number in known:
                continue
            row = self._unanswered[number]
            value = outgoing_value(row["value"])
            if row["begun"]:
                self._answer(not_done(value, INTERRUPTED), number)
            else:
                self._start(number, row)

    def under_way(self) -> dict[str, str | None]:
        """The `id` of each value that is not answered yet (`Request`), and the path of the object that waits for it."""
        with self._lock:
            return {row["id"]: outgoing_value(row["value"])["object"] for row in self._unanswered.values()}

    def answered(self, number: int, event: dict[str, Any], reason: str | None) -> None:
        """The world took the event that answers a value, or refused it for a reason. If it refused what was got, the object
        is told that nothing was; what it does not want to know either is over for it."""
        with self._lock:
            row = self._unanswered.get(number)
            if row is None:
                return
            if reason is not None:
                other = not_done(outgoing_value(row["value"]), reason)
                if other["kind"] != event["kind"]:
                    self._answer(other, number)
                    return
                _LOG.warning("what became of %d is not wanted: %s", number, reason)
            del self._unanswered[number]
            self._save()

    def unanswered(self, component: str) -> list[tuple[str, dict[str, Any]]]:
        """The `Request.id` and the value of all that a component sent and does not know yet what became of it."""
        with self._lock:
            rows = [(row["id"], outgoing_value(row["value"])) for row in self._unanswered.values()]
        return [(id, value) for id, value in rows if value["component"] == component]

    def _start(self, number: int, row: dict[str, Any]) -> None:
        value = outgoing_value(row["value"])
        component = value["component"]
        if self._performer(value) is None:
            self._answer(not_done(value, f"nothing here sends what {component} asks for: {value['kind']}"), number)
            return
        acts, component = value["kind"] == ACT, f"{component} {ACT}" if value["kind"] == ACT else component  # these wait for no message, and no message for them
        with self._lock:
            waiting = self._waiting.setdefault(component, deque())
            waiting.append((number, row))
            at_once = AT_ONCE if acts or component in IN_NO_ORDER else 1
            if self._closing.is_set() or sum(name == component for name in self._threads.values()) >= at_once:
                return
            thread = threading.Thread(target=self._work, args=(component,), name=f"world-{component}", daemon=True)
            self._threads[thread] = component
            thread.start()

    def _work(self, component: str) -> None:
        while True:
            with self._lock:
                waiting = self._waiting[component]
                if not waiting or self._closing.is_set():
                    del self._threads[threading.current_thread()]
                    return
                number, row = waiting.popleft()
            event = self._perform(number, row)
            if not self._closing.is_set():  # else it is unanswered, and the next process says so
                self._answer(event, number)

    def _perform(self, number: int, row: dict[str, Any]) -> dict[str, Any]:
        value = outgoing_value(row["value"])
        performer, repeatable = self._performer(value)

        def begin() -> None:
            if not repeatable:
                with self._lock:
                    row["begun"] = True
                    self._save()

        try:
            kind, content = performer(Request(number, row["id"], value, self._closing, begin))
            return exchanged(value["component"], kind, object=value["object"], content=content)
        except NotDone as err:
            return not_done(value, str(err), **err.content)
        except Exception as err:
            _LOG.warning("%s of %s was not done", value["kind"], value["component"], exc_info=True)
            return not_done(value, f"{type(err).__name__}: {err}")

    def close(self) -> None:
        """Stop. What is not over stays noted. Waits for what may not be done twice, which holds the work directory."""
        with self._lock:
            self._closing.set()
            again = {component for (component, _), (_, repeatable) in self._performers.items() if repeatable} - {
                component for (component, _), (_, repeatable) in self._performers.items() if not repeatable}
            threads = [thread for thread, component in self._threads.items() if component not in again]
        for thread in threads:
            thread.join(CLOSING)


# The performers.


def _allowed(identity: Any, capability: str, name: str) -> None:
    if not identity.allows(capability):
        raise NotDone(f"{name} is turned off for this agent")


def open_page(identity: Any) -> Performer:
    """Fetch a page as the feeds fetch an article: over HTTP, without a browser, and only from public addresses, which is checked
    again at every redirect."""
    from harness_agent.places.feeds import FeedWatch, extract_article_text, page_title

    def perform(request: Request) -> tuple[str, dict[str, Any]]:
        _allowed(identity, "browser", "the browser")
        got = FeedWatch._default_fetch_article(request.content["url"])
        if not got["ok"]:
            raise NotDone(": ".join(str(got[name]) for name in ("error", "detail", "content_type", "content_encoding") if got.get(name)))
        text, _ = extract_article_text(got["raw_bytes"], content_type=got["content_type"], charset=got["charset"])
        title = page_title(got["raw_bytes"], content_type=got["content_type"], charset=got["charset"])
        return OPENED, {"title": title, "text": text}

    return perform


def search_web(identity: Any) -> Performer:
    """Search with the provider that the settings name, as `search()` of a conversation does."""

    def perform(request: Request) -> tuple[str, dict[str, Any]]:
        from harness.sdk import Credentials, Settings, data, web_search

        _allowed(identity, "web_search", "web search")
        provider = str((Settings(data()).get().get("search") or {}).get("provider") or "auto").strip().lower()
        if provider == "off":
            raise NotDone("web search is turned off")
        _, results = web_search({"provider": provider}, request.content["query"], secret=Credentials(data()).secret)
        return OPENED, {"results": [{name: str(one.get(name) or "") for name in ("title", "url", "text")} for one in results]}

    return perform


def execute_command(identity: Any, holding: Callable[[str], dict[str, Any] | None]) -> Performer:
    """Execute a command at the `place` that the value names, a folder here or on another machine, or else in the work directory, with the environment
    that commands of a coding session have there (`harness_workspace`): the same process tree, time limit, limit of the output and variables.

    Before that the value is compared with what the object that sent it has of the command: `holding(path)` gives its content. What is not there is
    not executed. That is so too for one that was taken by an earlier process. It is not asked who may have a command executed: the world did
    that when the object sent it. Nor does this help against whoever changes the files of the world as well as the note of what was taken."""

    def perform(request: Request) -> tuple[str, dict[str, Any]]:
        try:
            worker = importlib.import_module("harness_workspace.worker")
        except ImportError:
            raise NotDone("the package workspace, which executes commands, is not installed") from None
        content = request.content
        place = content.get("place") or {"folder": str(identity.workspace_dir())}
        if request.closing.is_set():
            raise NotDone(INTERRUPTED)
        if (why := _not_started(holding(request.value["object"]), content)) is not None:
            raise NotDone(f"not executed: {why}")
        try:
            where = {"ssh": place["ssh"], "ssh_client": ssh.POOL.get(place["ssh"])} if "ssh" in place else {"folder": place["folder"]}
            with TemporaryDirectory(prefix="harness-world-", ignore_cleanup_errors=True) as artifacts:
                try:
                    environment = worker.create_environment(artifacts=artifacts, project=False, **where)
                except (OSError, ValueError) as error:  # the folder is gone
                    raise NotDone(str(error)) from None
                try:
                    result, output = _executed(environment, request)
                finally:
                    environment.close()
        except ssh.SshError as error:
            raise NotDone(". ".join(part for part in (str(error), error.fix) if part)) from None
        if result["status"] == "exited":
            return ENDED, {"number": content["number"], "exit_code": result["exit_code"], "output": output}
        reasons = {"timeout": f"stopped: it was not over after {content['seconds']} seconds", "output_limit": "stopped: its output was too long"}
        raise NotDone(reasons.get(result["status"], f"it is {result['status']}"), output=output)

    return perform


def _not_started(own: dict[str, Any] | None, asked: dict[str, Any]) -> str | None:
    """Why the object with this content did not start such a command, None if it did and does not know of its end."""
    one = next((one for one in (own or {}).get("commands", []) if one["number"] == asked["number"]), None)
    if one is None:
        return "it is not known where it was to be executed for"
    if one["state"] != STARTED:
        return f"it is {one['state']} there"
    if (one["command"], one["seconds"], own.get("place")) != (asked["command"], asked["seconds"], asked.get("place")):
        return "it is not the command that was started, or not the place"
    return None


WINDOW = 64_000  # bytes of an output at once: what a machine gives at most
UNANSWERED = 60.0  # seconds that a machine may not answer after the command must be over


def _executed(environment: Any, request: Request) -> tuple[dict[str, Any], str]:
    """What became of a command in an environment of `harness_workspace`, and its whole output. It is asked from time to time."""
    seconds, episode = request.content["seconds"], environment.reset("free", 0).episode_id

    def do(step: int, **command: Any) -> dict[str, Any]:
        return environment.call("tick", {"episode_id": episode, "step": step, "command": command})["result"]

    request.begin()
    started = do(0, type="run", command=request.content["command"], timeout=seconds)
    if "process_id" not in started:
        raise NotDone(started.get("message") or "the command was not started")
    process, until, pause, result = started["process_id"], time.monotonic() + seconds + UNANSWERED, 0.02, {}
    while not result.get("ready"):
        if request.closing.wait(pause):
            raise NotDone(INTERRUPTED)
        pause = min(pause * 1.5, 0.5)
        try:
            result = environment.call("process", {"episode_id": episode, "process_id": process})
        except ssh.SshError as error:
            if error.code != "timeout" or time.monotonic() > until:
                raise NotDone(f"the connection was lost before the command was over, and it is not known what became of it: {error}") from None
    parts: list[str] = []
    window: dict[str, Any] = {"next_offset": 0, "truncated": True}
    while window["truncated"]:
        window = do(len(parts) + 1, type="output", process_id=process, offset=window["next_offset"], limit=WINDOW)
        if "text" not in window:
            raise NotDone(f"its output was not read: {window.get('message')}")
        parts.append(window["text"])
    return result, "".join(parts).replace("\r\n", "\n")
