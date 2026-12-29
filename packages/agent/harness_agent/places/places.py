"""The places an identity is connected to: spaces, such as the accounts of chat platforms.

places.json in the identity folder lists them:

    {"id": "room", "kind": "space", "title": "The shared room", "address": "ws://..."}
    {"id": "chat-2", "kind": "space", "title": "Example chat", "channel": "chat",
     "serve": ["chat", "--config", "channels/chat-2.json"], "values": {"dm": "pairing"},
     "secrets": {"CHAT_TOKEN": "HARNESS_CHANNEL_CHAT_2_TOKEN"}}
    {"id": "mcp-notes", "kind": "mcp", "title": "Notes", "server": "notes"}
    {"id": "browser", "kind": "browser", "title": "browser"}
    {"id": "desktop", "kind": "desktop", "title": "desktop"}

A space is entered through the Agent Space Protocol at its address (a space a package
serves, `serve`, is started by the life and entered at the address it prints); what it
pushes reaches the life as events. A chat channel's account is such a space (`channel`: its
kind, channels.py): `values` are its settings, and `secrets` names the credentials it is
given in its environment ({variable: the name it is kept under}), never kept here. One that is `disconnected` is not opened. An `mcp` is a server of tools
of the host (`harness mcp`), connected for this identity (places/servers.py).

The folders and machines that an earlier version listed here are workspaces of the Terminal now (runtime/life_terminal.py); what the file has of
them stays, and none of it is opened."""
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from harness_agent.memory.state import identifier, read, save

KINDS = ("space", "browser", "desktop", "mcp")
# Environments with one body: one chat at a time.
SINGLE_BODY = ("desktop",)

# A space's action outcome is waited for ACT; a space not there is tried again after RETRY, doubling up to RETRY_MAX.
ACT_SECONDS, RETRY_SECONDS, RETRY_MAX = 90.0, 10.0, 300.0


def load(identity) -> list:
    return [dict(row) for row in read(identity.directory / "places.json", [])]


def store(identity, rows) -> None:
    save(identity.directory / "places.json", rows)


def add(identity, kind, *, id=None, title=None, **fields) -> dict:
    """Connect a place (harness agent connect, Settings › Computer and Connectors)."""
    if kind not in KINDS:
        raise ValueError(f"a place is one of {', '.join(KINDS)}")
    rows = load(identity)
    place = identifier(id or kind)
    if any(row["id"] == place for row in rows):
        raise ValueError(f"place {place!r} is connected already")
    if kind == "space" and not (fields.get("address") or fields.get("serve")):
        raise ValueError("a space place needs its address (or what serves it)")
    row = {"id": place, "kind": kind, "title": title or place, **fields}
    rows.append(row)
    store(identity, rows)
    return row


def put(identity, row) -> None:
    """Keep what is known of a place, in place of what was."""
    rows = load(identity)
    store(identity, [row if one["id"] == row["id"] else one for one in rows] + ([] if any(one["id"] == row["id"] for one in rows) else [row]))


def found(identity, place):
    """What is known of a place, or None."""
    return next((row for row in load(identity) if row["id"] == place), None)


def remove(identity, place) -> None:
    store(identity, [row for row in load(identity) if row["id"] != place])


class Place:
    """A connected place: tells the life what happens there (`tell(place, entry)`)."""

    single_body = False

    def __init__(self, row, tell):
        self.row, self.id, self.kind, self.tell = row, row["id"], row["kind"], tell
        self.online = False

    def start(self) -> None:
        self.online = True

    def close(self) -> None:
        self.online = False

    def describe(self) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.row.get("title"), "online": self.online,
                "single_body": self.single_body}


class SpacePlace(Place):
    """A space entered at its address; started first when a package serves it.

    It follows its connection: offline while the connection is down, online again when the
    participant is back with its presence. When the space restarted (the presence could not be
    resumed) it enters again; when the space did not come back within `reconnect_for` seconds, or
    the process serving it ended, it connects again (starting that process again), at once when
    the place had been up for a while, else after `retry` seconds, doubling up to RETRY_MAX. Either
    way the life hears every entry after the last one it heard."""

    _CHILD_GRACE_SECONDS = 3.0

    def __init__(self, row, tell, *, key=None, folder=None, act_timeout=ACT_SECONDS, reconnect_for=None,
                 retry=RETRY_SECONDS):
        super().__init__(row, tell)
        self.key, self.folder = key, folder
        # act_timeout: how long an action's outcome is waited for; reconnect_for: how long a
        # dropped connection may take to come back (None: the environment's default).
        self.act_timeout, self.reconnect_for, self.retry = act_timeout, reconnect_for, retry
        self.environment = None
        self.presence = None
        self.child = None
        self._child_tree = None
        self._child_grace = self._CHILD_GRACE_SECONDS
        self._child_cleanup_lock = threading.Lock()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._entering = None    # the token of the thread that is entering
        self._after = None       # where the life was in the space's record when the place lost it
        self._wait = retry       # how long to wait before the next try
        self._entered = 0.0      # when it was entered last (time.monotonic)
        self._told = None        # the reason it is offline, as last told

    def _serve(self) -> str:
        args = [sys.executable, "-m", "harness.space.serve", *self.row["serve"]]
        if self.key is not None and "--owner" not in args:
            # The identity this account belongs to may take the owner role there.
            args += ["--owner", self.key.identity]
        from harness.sdk import ProcessTree, python_launch, python_path

        log = Path(self.folder or ".") / "logs" / f"place-{self.id}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        secrets = {}
        if self.row.get("secrets"):
            from harness.sdk import Credentials, data

            kept = Credentials(data())
            secrets = {name: kept.secret(key) for name, key in self.row["secrets"].items() if kept.secret(key)}

        env = {
            **os.environ,
            **secrets,
            "PYTHONPATH": python_path(os.environ.get("PYTHONPATH")),
            "HARNESS_SPACE_WATCH_STDIN": "1",
        }
        args, env = python_launch(args, env)
        with log.open("ab") as stderr_log:
            child, tree = ProcessTree.start(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_log,
                cwd=self.folder,
                env=env,
            )
        with self._lock:
            if self._stop.is_set():
                stopped_early = True
            else:
                stopped_early = False
                self.child = child
                self._child_tree = tree
        if stopped_early:
            self._terminate_child(child, tree)
            raise RuntimeError(f"the space of {self.id} was closed while starting")
        # Keep child.stdout open after reading the ready line until _watch()/_stop_child()
        # closes it so the child never hits a premature broken pipe during normal operation.
        try:
            line = child.stdout.readline()
        except (OSError, ValueError):
            line = b""
        if not line:
            raise RuntimeError(f"the space of {self.id} did not start (exit {child.poll()})")
        return json.loads(line)["space"]

    def start(self) -> None:
        self._begin()

    def _begin(self, delay=0.0, *, closing=None) -> None:
        """Enter on a thread of its own, one at a time: after closing the environment it lost
        (and the process that served it) and waiting `delay` seconds."""
        with self._lock:
            if self._entering is not None or self._stop.is_set():
                return
            self._entering = token = object()
        threading.Thread(target=self._enter, args=(token, delay, closing), name=f"place-{self.id}",
                         daemon=True).start()

    def _enter(self, token, delay=0.0, closing=None) -> None:
        from harness.sdk import SpaceEnvironment

        try:
            if closing is not None:
                closing.close()
                self._stop_child()
            if delay and self._stop.wait(delay):
                return
            while not self._stop.is_set():
                environment = None
                try:
                    address = self.row.get("address") or self._serve()
                    role = "owner" if self.row.get("serve") and self.key is not None else None
                    options = {} if self.reconnect_for is None else {"reconnect_for": self.reconnect_for}
                    environment = SpaceEnvironment.connect(address, key=self.key, timeout=60, role=role, **options)
                    environment.on_connection(lambda change, environment=environment:
                                              self._connection(environment, change))
                    environment.listen(lambda entry: self.tell(self.id, entry), after=self._after)
                    environment.on_outcome(lambda outcome, verb: self.tell(self.id, {
                        "type": "asp.outcome", "verb": verb, "end": getattr(outcome.end, "value", outcome.end),
                        "reason": getattr(outcome.reason, "code", None) if outcome.reason else None,
                        "source": f"presence/{self.presence}"}))
                    with self._lock:
                        stopped = self._stop.is_set()
                        child = self.child
                        if not stopped:   # entered: losing it from now on enters again
                            self.environment, self.presence = environment, environment.presence
                            self._entered, self._entering = time.monotonic(), None
                    if stopped:
                        environment.close()
                        self._stop_child()
                        return
                    self._set_online(True, environment)
                    self._watch(child, environment)
                    return
                except Exception as error:  # an environment that is not there yet: tried again, less often
                    if environment is not None:
                        environment.close()
                    self._set_online(False, reason=f"{type(error).__name__}: {error}")
                    self._stop_child()
                    if self._stop.wait(self._wait):
                        return
                    self._wait = min(self._wait * 2, RETRY_MAX)
        finally:
            with self._lock:
                if self._entering is token:
                    self._entering = None

    def _connection(self, environment, change) -> None:
        """What came of the connection to the space (SpaceEnvironment.on_connection), on its
        participant's thread."""
        if environment is not self.environment or self._stop.is_set():
            return
        if change == "disconnect":
            self._set_online(False, reason="the connection to the space dropped")
        elif change == "reconnect":
            self._set_online(True, environment)
        elif change == "lost":
            self._set_online(False, reason="the space restarted")
            threading.Thread(target=self._again, args=(environment,), name=f"place-{self.id}", daemon=True).start()
        elif change == "gone":
            self._lose(environment, "the space did not come back")

    def _again(self, environment) -> None:
        """Enter the space that restarted again: a new presence, listening on from the last entry."""
        try:
            environment.enter()
        except Exception as error:
            self._lose(environment, f"the space restarted and could not be entered again ({type(error).__name__}: "
                                    f"{error})")
            return
        with self._lock:
            if environment is not self.environment:
                return
            self.presence = environment.presence
            self._entered = time.monotonic()
        self._set_online(True, environment)

    def _lose(self, environment, reason) -> None:
        """The place lost `environment` for good: offline, and connected again."""
        with self._lock:
            if environment is not self.environment or self._stop.is_set():
                return
            self.environment = None
            self._after = environment.position()
            if time.monotonic() - self._entered >= self._wait:
                delay, self._wait = 0.0, self.retry   # it had been up for a while: again at once
            else:
                delay, self._wait = self._wait, min(self._wait * 2, RETRY_MAX)
        self._set_online(False, reason=reason)
        self._begin(delay, closing=environment)

    def _watch(self, child, environment) -> None:
        """When the process that serves the space ends, the place has lost it."""
        if child is None:
            return

        def wait():
            code = child.wait()
            with self._child_cleanup_lock:
                with self._lock:
                    tree = self._child_tree if self.child is child else None
                    if self.child is child:
                        self._child_tree = None
                if tree is not None:
                    tree.terminate(force=False, grace=0.5)
                stdin = getattr(child, "stdin", None)
                if stdin is not None:
                    with contextlib.suppress(OSError, ValueError):
                        stdin.close()
                stdout = getattr(child, "stdout", None)
                if stdout is not None:
                    with contextlib.suppress(OSError, ValueError):
                        stdout.close()
            self._lose(environment, f"the process serving the space ended (exit {code})")

        threading.Thread(target=wait, name=f"place-{self.id}-serve", daemon=True).start()

    def _terminate_child_locked(self, child, tree) -> None:
        """Gracefully signal stdin EOF, wait briefly, then terminate the process tree.
        Caller must hold `self._child_cleanup_lock`."""
        stdin = getattr(child, "stdin", None) if child is not None else None
        if stdin is not None:
            with contextlib.suppress(OSError, ValueError):
                stdin.close()
        if child is not None and child.poll() is None and stdin is not None:
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                child.wait(timeout=self._child_grace)
        if tree is not None:
            if child is None or child.poll() is None:
                tree.terminate(force=True)
            else:
                tree.terminate(force=False, grace=0.5)
        elif child is not None and child.poll() is None:
            with contextlib.suppress(OSError):
                child.terminate()
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    child.kill()
                with contextlib.suppress(OSError):
                    child.wait(5)
        if child is not None:
            stdout = getattr(child, "stdout", None)
            if stdout is not None:
                with contextlib.suppress(OSError, ValueError):
                    stdout.close()

    def _terminate_child(self, child, tree) -> None:
        with self._child_cleanup_lock:
            self._terminate_child_locked(child, tree)

    def _stop_child(self) -> None:
        with self._child_cleanup_lock:
            with self._lock:
                child = self.child
                tree, self._child_tree = self._child_tree, None
            if child is None and tree is None:
                return
            self._terminate_child_locked(child, tree)

    def _set_online(self, online, environment=None, *, reason=None) -> None:
        """Online (with `environment`, while it is the place's and connected with its presence)
        or offline, told to the life when that changes (and when it is offline for another
        reason; a reason is told once, not every try)."""
        with self._lock:
            if online and (environment is not self.environment or not environment.connected):
                return
            tell = online != self.online or (not online and reason != self._told)
            self.online, self._told = online, (None if online else reason)
        if tell:
            self.tell(self.id, {"type": "place.online", "data": {"online": True}, "source": "place"} if online
                      else {"type": "place.offline", "data": {"reason": reason}, "source": "place"})

    def vocabulary(self) -> dict:
        return self.environment.vocabulary() if self.environment is not None else {}

    def account(self) -> dict:
        """What the space says of the account it is for, `online` among it; nothing if it does not."""
        things = self.environment.things() if self.environment is not None else []
        return next((one for one in things if str(one.get("type")).endswith(".account")), {})

    def act(self, verb, args=None, object=None) -> dict:
        """One action in the space: its outcome as the space gave it (id, end, result, reason
        with code, text and data, effects, known, unconfirmed, seq). When none comes within
        `act_timeout` seconds, an unknown outcome that says the action may still finish and
        names its ID; the life is told its outcome if it comes."""
        from harness.sdk import outcome_message

        environment = self.environment
        if environment is None or not self.online:
            return {"end": "refused", "reason": {
                "code": "closed", "text": f"the place is offline: {self._told}" if self._told
                else "the place is not connected"}}

        def late(outcome, presence=self.presence):
            message = outcome_message(outcome)
            self.tell(self.id, {"type": "asp.outcome", "verb": verb, "end": message.get("end"),
                                "reason": (message.get("reason") or {}).get("code"), "data": message,
                                "source": f"presence/{presence}"})

        return outcome_message(environment.attempt(verb, args or {}, object=object, timeout=self.act_timeout,
                                                   late=late))

    def close(self) -> None:
        with self._lock:
            self._stop.set()
            environment, self.environment = self.environment, None
        if environment is not None:
            environment.close()
        self._stop_child()
        super().close()


class TaskPlace(Place):
    """A browser or the desktop: reached through the task engine's environment of that kind."""

    def __init__(self, row, tell):
        super().__init__(row, tell)
        self.single_body = row["kind"] in SINGLE_BODY


def open_place(row, tell, *, key=None, folder=None) -> Place:
    if row["kind"] == "space":
        return SpacePlace(row, tell, key=key, folder=folder)
    if row["kind"] == "mcp":
        from harness_agent.places.servers import ServerPlace

        return ServerPlace(row, tell, folder=folder)
    return TaskPlace(row, tell)
