"""The runtime's environment, reached as an Agent Space Protocol participant.

The run, the host and the kernel use an environment through one interface (tools, reset,
call, managed_call, sensitive_approval, close: core/contracts.py Environment). SpaceEnvironment
is that interface over a participant of a space: every call becomes a protocol message, and
every action comes back with exactly one typed outcome (agent_space.Outcome: End, Reason).

- `SpaceEnvironment.for_worker(endpoint, ...)` starts the translation layer beside a worker
  (harness.space.translate) and enters it as the owner; `kernel_token` lets the conversation's
  programs enter the same space as members.
- `SpaceEnvironment.connect(address, ...)` enters any space: the translation layer of another
  process, or a space that speaks the protocol itself.
- `SpaceEnvironment.local(environment)` serves an environment object of this process
  (a host-owned lease) through the translation layer on a thread of its own.

A call that is an action returns the worker's result when the outcome is done, and the
envelope of a refused tick as the worker gave it (the shield stopped the command); any other
outcome raises ActionFailed, a RuntimeError whose text is the reason's text (the worker's own
error text) and whose `outcome` is the typed outcome. `outcomes` keeps every outcome of this
participant, for the trace. `attempt` is one action whose outcome comes back as the space gave
it, whatever its end.

A participant of a space at a ws:// or http:// address reconnects by itself when the connection
drops and resumes its presence. `on_connection` tells what came of that: back with the same
presence, back without it (the space restarted: `enter` enters again and listens on from the last
entry seen), or not back in time (close it and connect again, listening on from its `position`).
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from typing import Any

from agent_space import End, Outcome, OutcomeError, SyncParticipant, generate_key

from harness.core.contracts import Observation

PROTOCOL_VERSION = 0
# How long a participant that lost its connection tries to reconnect (the SDK's default).
RECONNECT_SECONDS = 60.0
# Default upper bound for read-only state/observe RPCs (avoiding 600s silent hangs).
OBSERVE_TIMEOUT_SECONDS = 60.0
# Wait slice for cooperative cancellation so Entry.cancel() and async exceptions exit promptly.
CANCEL_POLL_SECONDS = 0.1


def _check_entry_cancelled() -> None:
    from harness.runtime.execution.entries import Cancelled, current_entry

    owner = current_entry()
    if owner is not None and owner._cancel.is_set():
        raise Cancelled(f"entry {owner.id} ({owner.name}) was cancelled")


class ActionFailed(RuntimeError):
    """An action of a space whose outcome is not done (nor a refusal the caller reads)."""

    def __init__(self, outcome: Outcome, text: str | None = None):
        self.outcome = outcome
        reason = outcome.reason
        super().__init__(text or (reason.text if reason and reason.text else f"{outcome.end}" + (f": {reason.code}" if reason else "")))


class SpaceEnvironment:
    """An environment the runtime reaches as a participant of a space (see the module)."""

    name = "space"

    def __init__(self, participant: SyncParticipant, *, address: str, timeout: float = 600.0, approval_key=None,
                 host_controls=(), relay=None, child=None, child_tree=None, kernel_token=None, role=None, local=None,
                 reconnect_for: float | None = None, observe_timeout: float | None = None):
        self.participant = participant
        self.address = self.endpoint = address
        self.timeout = timeout
        self.observe_timeout = observe_timeout
        # How long it may take to come back after the connection drops; None: it does not try.
        self.reconnect_for = reconnect_for
        self.approval_key = approval_key
        self.host_controls = frozenset(host_controls)
        self.program_controls = frozenset()
        self.relay = relay
        self.kernel_token = kernel_token
        self.role = role
        self.outcomes: deque[Outcome] = deque(maxlen=1000)
        self._child = child
        self._child_tree = child_tree
        self._local = local
        self._ids = itertools.count(1)
        self._prefix = secrets.token_hex(4)
        self._tells = None
        self._listeners: list = []
        self._outcome_listeners: list = []
        self._connection_listeners: list = []
        self._subscribed = False
        self._closed = False
        self._presence_lost = False   # the space could not resume the presence on reconnecting
        self._gone_timer = None
        self._waiting: dict[str, dict] = {}   # the attempts under way: {action ID: their wait}
        self._wait_lock = threading.Lock()
        hello = participant.hello
        self.space = hello.get("space")
        self.capabilities = hello.get("capabilities") or {}
        self.worker = hello.get("harness.worker") or {}
        self.kind = self.worker.get("kind")
        self.joined = participant.join(role) if role else participant.join()
        self.presence = self.joined.get("presence")
        self._seen = participant.participant.last_seq   # the last entry taken (the head when it entered)
        self._vocabulary = None
        for change in ("disconnect", "lost", "reconnect"):
            participant.on(change, lambda change=change: self._connection(change))

    # -- Entering ---------------------------------------------------------------------------

    @classmethod
    def for_worker(cls, endpoint: str, *, timeout: float = 600.0, approval_key=None,
                   python: str | None = None, role: str = "evaluator", episode: str | None = None) -> "SpaceEnvironment":
        """Start the translation layer beside the worker at `endpoint` and enter it; `episode`:
        one the worker is in already, which the layer adopts instead of starting one."""
        key = generate_key()
        kernel_token = secrets.token_hex(16)
        command = [python or sys.executable, "-m", "harness.space.translate", "--worker", endpoint,
                   "--listen", "ws://127.0.0.1:0", "--startup-from-stdin"]
        from harness.core.procs import ProcessTree, hidden_window_kwargs
        from harness.interpreter import python_launch
        from harness.paths import python_path

        # The worker's Python imports the core (and its SDK) as a worker does (paths.import_roots).
        command, env = python_launch(command, {**os.environ, "PYTHONIOENCODING": "utf-8",
                                               "PYTHONPATH": python_path(os.environ.get("PYTHONPATH"))})
        child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
                                 start_new_session=os.name != "nt", **hidden_window_kwargs())
        child_tree = None
        startup = {"owner": key.identity, "tokens": {kernel_token: "kernel"}, "timeout": timeout,
                   **({"episode": episode} if episode else {}),
                   **({"approval_key": approval_key} if approval_key else {}),
                   **({"worker_token": os.environ["HARNESS_WORKER_TOKEN"]} if os.environ.get("HARNESS_WORKER_TOKEN") else {})}
        try:
            child_tree = ProcessTree(child)
            child.stdin.write((json.dumps(startup) + "\n").encode())
            child.stdin.flush()
            line = child.stdout.readline()
            if not line:
                raise RuntimeError(f"the translation layer for {endpoint} did not start (exit {child.wait(10)})")
            address = json.loads(line)["space"]
            participant = SyncParticipant.connect(address, key=key, reconnect=False,
                                                  client={"name": "the-harness"})
            return cls(participant, address=address, timeout=timeout, approval_key=approval_key, child=child,
                       child_tree=child_tree, kernel_token=kernel_token, role=role)
        except BaseException:
            _stop(child, child_tree)
            raise

    @classmethod
    def connect(cls, address: str, *, token: str | None = None, key=None, role: str | None = None,
                timeout: float = 300.0, host_controls=(), relay=None,
                reconnect_for: float = RECONNECT_SECONDS) -> "SpaceEnvironment":
        """Enter the space at `address` (a ws:// or http:// URL, or a command). At a URL, a
        connection that drops is tried again for `reconnect_for` seconds."""
        reconnect = address.startswith(("ws", "http"))
        participant = SyncParticipant.connect(address, key=key if token is None else None, token=token,
                                              reconnect=reconnect, reconnect_for=reconnect_for,
                                              client={"name": "the-harness"})
        try:
            return cls(participant, address=address, timeout=timeout, host_controls=host_controls, relay=relay,
                       role=role, reconnect_for=reconnect_for if reconnect else None)
        except BaseException:
            _close_participant(participant)   # entering was refused: the connection is not left open
            raise

    @classmethod
    def local(cls, environment, *, timeout: float = 600.0) -> "SpaceEnvironment":
        """Serve an environment object of this process through the translation layer, on a
        thread of its own, and enter it as the owner."""
        import asyncio

        from harness.space.translate import WorkerSpace

        key = generate_key()
        ready, holder = threading.Event(), {}

        def serve():
            async def main():
                space = WorkerSpace(_ObjectWorker(environment), owner=key.identity)
                holder["space"] = space
                await space.serve("ws://127.0.0.1:0", lambda address: (holder.update(address=address), ready.set()))

            try:
                asyncio.run(main())
            except BaseException as error:  # noqa: BLE001 - reported to the caller below
                holder["error"] = error
                ready.set()

        thread = threading.Thread(target=serve, daemon=True, name="space")
        thread.start()
        ready.wait(60)
        if "address" not in holder:
            raise RuntimeError(f"the translation layer did not start: {holder.get('error')!r}")
        participant = SyncParticipant.connect(holder["address"], key=key, reconnect=False, client={"name": "the-harness"})
        env = cls(participant, address=holder["address"], timeout=timeout, role="evaluator", local=holder)
        env.approval_key = getattr(environment, "approval_key", None)
        return env

    def member(self) -> "SpaceEnvironment":
        """The same space entered as a member (the calls anyone may make), as programs do."""
        return SpaceEnvironment.connect(self.address, token=self.kernel_token, timeout=self.timeout) \
            if self.kernel_token else self

    # -- The environment interface -------------------------------------------------------------

    def describe(self) -> dict:
        w = self.worker
        return {"protocol_version": w.get("protocol_version", 1), "name": w.get("name") or self.space,
                "tools": [], "methods": [v.split(".", 1)[1] for v in self.verbs()],
                **({"managed_approval": True} if w.get("managed_approval") else {}),
                **({"managed_control_calls": w["managed_control_calls"],
                    "program_control_calls": w.get("program_control_calls", []),
                    "authenticated_controls": True} if w.get("managed_control_calls") else {})}

    def tools(self) -> list[dict]:
        """Checks the space and takes the worker's name and host controls, as a worker's
        describe did."""
        description = self.describe()
        if self.worker and description["protocol_version"] != 1:
            raise ValueError("Unsupported worker protocol version")
        if self.approval_key:
            if not (self.worker.get("managed_control_calls") or self.worker.get("managed_approval")):
                raise RuntimeError("Worker did not enable authenticated controls")
            self.host_controls = frozenset([*self.worker.get("managed_control_calls", ()), "sensitive_approval"])
            self.program_controls = frozenset(self.worker.get("program_control_calls", ())) & self.host_controls
        self.name = description["name"]
        return []

    def vocabulary(self) -> dict:
        if self._vocabulary is None:
            self._vocabulary = self._await(self.participant.participant.vocabulary(), self._observe_timeout())
        return self._vocabulary

    def verbs(self) -> dict:
        return self.vocabulary().get("verbs") or {}

    def reset(self, task: str, seed: int) -> Observation:
        """A new episode of `task` with `seed` (the capability episode), its first observation.
        A space without episodes: the presence is the episode."""
        if self.worker or "episode" in self.capabilities and task not in (None, "free"):
            out = self._finish(self.participant.participant, {"type": "episode", "task": task, "seed": seed})
            if "observation" in (out.result or {}):
                return Observation(**out.result["observation"])
        return Observation(self.presence, 0, "", self._state())

    # -- A space that is not a worker (one entered by its address) -------------------------------

    def _state(self) -> dict:
        seen = self._observe([])
        things = (seen.get("structure") or {}).get("things") or []
        return {"step": 0, "seq": seen.get("seq"), "things": len(things), "ended": False}

    def _generic(self, name: str, arguments: dict):
        """The worker protocol's calls for a space that is not a worker: what it can say of
        itself, from its hello and its observations; nothing ticks."""
        if name == "profile":
            pace = self.capabilities.get("pace") or {}
            return {"kind": "space", "name": self.space, "benchmark": "space", "control_hz": 1,
                    "step_seconds": pace.get("step_seconds"), "steps_shown": False,
                    "physical": False}
        if name == "state":
            return self._state()
        if name == "observe":
            return {"state": self._state(), "images": {}}
        if name == "claim_outcome":
            return {"token": "asp-score"}
        if name == "outcome":
            if self.joined.get("role") == (self.capabilities.get("episode") or {}).get("evaluator", "evaluator"):
                return self._finish(self.participant.participant, {"type": "score"}).result["score"]
            return {"success": None, "reward": None, "process_score": None, "steps": 0, "closed": True}
        if name == "tick":
            return {"executed": True, "shield": {"command": arguments.get("command"), "reasons": []},
                    "state": self._state()}
        if "." in name:
            return self.act(name, arguments)
        raise RuntimeError(f"{name} is not a verb of this space: its verbs are {', '.join(sorted(self.verbs()))}")

    def call(self, name: str, /, **arguments):
        if not self.worker:
            return self._generic(name, arguments)
        if name in self.host_controls and self.approval_key is None and self.relay is not None:
            return self.relay({"name": name, "arguments": arguments}, self.timeout)
        if name == "observe" and set(arguments) <= {"episode_id", "cameras"}:
            seen = self._observe(["text", *self._camera_forms(arguments.get("cameras"))])
            return _report(seen, self.kind)
        if name == "state":
            seen = self._observe([])
            return (_environment(seen).get("report") or {}).get("state")
        if name == "claim_outcome":
            return {"token": "asp-score"}
        if name == "outcome":
            out = self._finish(self.participant.participant, {"type": "score"})
            return out.result["score"]
        if name == "tell_to":
            return self._tell_to(arguments.get("url"), arguments.get("token"))
        return self.act(f"{self.kind}.{name}" if self.kind else name, arguments)

    def act(self, verb: str, args: dict | None = None, *, object: str | None = None, basis: int | None = None):
        """One action: the result when done; a refused tick's envelope; else ActionFailed."""
        rid = self.next_id()

        async def go():
            return await self.participant.participant.act(verb, object, args or {}, basis=basis, id=rid)

        outcome = self._await(go(), self.timeout + 30)
        self._outcome(outcome, verb)
        if outcome.end is End.DONE:
            return outcome.result
        data = outcome.reason.data if outcome.reason else None
        if outcome.end is End.REFUSED and isinstance(data, dict) and data.get("executed") is False:
            return data
        raise ActionFailed(outcome)

    def attempt(self, verb: str, args: dict | None = None, *, object: str | None = None, basis: int | None = None,
                timeout: float | None = None, late=None) -> Outcome:
        """One action, and its outcome as the space gave it, whatever its end. When none comes
        within `timeout` seconds (the environment's by default), when the connection ends first,
        or when the space restarted while it was under way, an unknown outcome under the action's
        ID says so: the action may still finish, or may have been done. It is never sent again
        under another ID; `late(outcome)` is called with its outcome if that comes after all."""
        import asyncio

        rid = self.next_id()
        closed = Outcome.of({"type": "outcome", "id": rid, "end": "refused",
                             "reason": {"code": "closed", "text": "the connection to the space is closed"}})
        if self._closed:
            return closed
        _check_entry_cancelled()
        # updates: the intermediate states that came (accepted, progress); timed_out: the wait
        # ended without its outcome; ended: no outcome of it is told any more.
        wait = {"id": rid, "event": threading.Event(), "outcome": None, "updates": [], "timed_out": False,
                "ended": False}

        async def go():
            pending = self.participant.participant.act(verb, object, args or {}, basis=basis, id=rid)
            pending.on_update(lambda message: wait["updates"].append(message.get("type")))
            return await pending

        def finished(future):
            if future.cancelled() or future.exception() is not None:
                return
            with self._wait_lock:
                if wait["ended"]:
                    return
                if not wait["timed_out"]:
                    wait["outcome"] = future.result()
                    wait["event"].set()
                    return
                self._waiting.pop(rid, None)   # it came after the wait ended
            if late is not None:
                late(future.result())

        with self._wait_lock:
            self._waiting[rid] = wait
        coro = go()
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self.participant._loop)
            future.add_done_callback(finished)
        except RuntimeError:   # its loop was closed meanwhile
            coro.close()
            with self._wait_lock:
                self._waiting.pop(rid, None)
            return closed
        seconds = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + float(seconds)
        try:
            while not wait["event"].is_set():
                _check_entry_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                wait["event"].wait(min(CANCEL_POLL_SECONDS, remaining))
        except BaseException:
            with self._wait_lock:
                wait["ended"] = True
                self._waiting.pop(rid, None)
            if not future.done():
                future.cancel()
            raise
        with self._wait_lock:
            if wait["outcome"] is None:
                wait["timed_out"] = True
                wait["outcome"] = _unknown(wait, "harness.no_outcome",
                                           f"no outcome within {seconds:g} s; the action may still finish",
                                           data={"id": rid, "seconds": seconds})
            else:
                self._waiting.pop(rid, None)
            return wait["outcome"]

    def _end_waits(self, code: str, text: str) -> None:
        """Every attempt under way ends with an unknown outcome, and one whose wait ended
        already is told of no outcome later: the presence that sent them is gone (on the
        participant's thread, or on closing)."""
        with self._wait_lock:
            for rid, wait in list(self._waiting.items()):
                wait["ended"] = True
                if wait["outcome"] is None:
                    wait["outcome"] = _unknown(wait, code, f"{text}; it may have been done")
                    wait["event"].set()
                self._waiting.pop(rid, None)

    def next_id(self) -> str:
        """An action ID of this participant: made by the runtime, unique for it."""
        return f"{self._prefix}.{next(self._ids)}"

    def managed_call(self, name, /, *, approval_key, **arguments):
        return self.call(name, **arguments)

    def sensitive_approval(self, op, *, approval_key, **arguments):
        return self.act(f"{self.kind}.sensitive_approval", {"op": op, **arguments})

    def execute(self, action, episode_id, step):
        raise RuntimeError("This environment accepts actions only through call('tick')")

    def close(self) -> None:
        self._closed = True
        self._end_waits("closed", "the connection to the space was closed before its outcome came")
        _close_participant(self.participant)
        if self._child is not None:
            _stop(self._child, self._child_tree)
            self._child = None
            self._child_tree = None
        if self._local and self._local.get("space"):
            space = self._local["space"]
            loop = space._loop
            if loop is not None:
                import asyncio

                asyncio.run_coroutine_threadsafe(space.space.close(), loop)

    # -- Helpers ----------------------------------------------------------------------------------

    def _camera_forms(self, cameras) -> list[str]:
        if not cameras or not self.kind:
            return []
        return [f"{self.kind}.{c}" for c in cameras]

    def _observe_timeout(self) -> float:
        if self.observe_timeout is not None:
            return self.observe_timeout
        cap = max(OBSERVE_TIMEOUT_SECONDS, (self.reconnect_for or 0.0) + 15.0)
        return min(self.timeout, cap)

    def _await(self, coro, timeout: float):
        """Run `coro` on the participant's loop in bounded wait slices so Entry.cancel()
        or an injected async exception interrupts the wait within the grace window."""
        import asyncio
        import concurrent.futures

        try:
            _check_entry_cancelled()
            future = asyncio.run_coroutine_threadsafe(coro, self.participant._loop)
        except BaseException:
            coro.close()
            raise
        deadline = time.monotonic() + float(timeout)
        try:
            while True:
                _check_entry_cancelled()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                try:
                    return future.result(timeout=min(CANCEL_POLL_SECONDS, remaining))
                except concurrent.futures.TimeoutError:
                    continue
        except BaseException:
            if not future.done():
                future.cancel()
            raise

    def _observe(self, forms: list[str]) -> dict:
        try:
            return self._await(self.participant.participant.observe(forms), self._observe_timeout())
        except OutcomeError as refused:
            raise ActionFailed(refused.outcome) from None

    def _finish(self, participant, message) -> Outcome:
        async def go():
            return await participant.request(message)

        out = self._await(go(), self.timeout + 30)
        self._outcome(out, message["type"])
        if not out.done:
            raise ActionFailed(out)
        return out

    # -- What the space pushes, and what came of this participant's actions ------------------------

    def listen(self, fn, *, after: tuple | None = None) -> None:
        """Call `fn(entry)` with every record entry the space pushes from now on (events of the
        space and of other participants, and the protocol's own entries, `asp.*`), each once
        and in order, on the participant's thread. With `after`, a `position()` of an earlier
        participant in this space, from the entry after it instead (see `_start`). The first
        listener decides where from."""
        self._listeners.append(fn)
        if not self._subscribed:
            self._subscribed = True
            # Every pushed message, not the participant's "event": that one drops what comes with
            # the answer to a subscription from an earlier entry (it reads the entries against
            # the subscription before the answer has set it). Entries are taken once, in order,
            # by their sequence number.
            self.participant.on("message", self._message)
            self._subscribe(self._start(after))

    def _message(self, message: dict) -> None:
        if message.get("type") != "event":
            return
        entry = message.get("entry") or {}
        seq = entry.get("seq")
        if not isinstance(seq, int) or seq <= self._seen:
            return
        if entry.get("type") != "asp.closing":   # sent outside the subscription too: not a position
            self._seen = seq
        self._entry(entry)

    @property
    def connected(self) -> bool:
        """Whether the connection is up and the presence is there (not lost)."""
        participant = self.participant.participant
        return not self._closed and participant.connected and participant.presence is not None

    def position(self) -> tuple:
        """Where this participant is in the space's record: (the space, the sequence number of
        the last entry it received, or of the record's head when it entered)."""
        return self.space, self._seen

    def _start(self, after: tuple | None) -> int | None:
        """The sequence number to listen from to miss nothing after the position `after`: the
        next entry when the record goes on from there; the first one it keeps when the record is
        a new one (another space, or a record that started again); None, with no position: the
        next new entry."""
        if after is None:
            return None
        space, seq = after
        record = self.participant.hello.get("record") or {}
        head, earliest = int(record.get("head") or 0), int(record.get("earliest") or 1)
        if space != self.participant.hello.get("space") or head < seq:
            return max(earliest, 1)
        return max(seq + 1, earliest, 1)

    def _subscribe(self, start: int | None) -> None:
        if start is not None:
            # Set before asking: what comes with the answer is taken, not seen as old (and a
            # participant that reconnects subscribes again from there).
            self._seen = self.participant.participant.last_seq = start - 1
        try:
            self.participant.subscribe(start, timeout=self.timeout)
        except OutcomeError as refused:
            # The record no longer keeps that entry: from the first one it keeps.
            reason = refused.outcome.reason
            earliest = reason.data.get("earliest") if reason and reason.code == "expired" and \
                isinstance(reason.data, dict) else None
            if earliest is None:
                raise
            self._subscribe(int(earliest))

    def enter(self) -> dict:
        """Enter again, after the space could not resume this participant's presence (it
        restarted: `lost`): a new presence in the same role, and what it listens to goes on from
        the entry after the last one it received."""
        after = self.position()
        self.joined = self.participant.join(self.role, timeout=self.timeout)
        self.presence = self.joined.get("presence")
        hello = self.participant.hello
        self.space, self.capabilities = hello.get("space"), hello.get("capabilities") or {}
        self._vocabulary = None
        if self._subscribed:
            self._subscribe(self._start(after))
        return self.joined

    def on_connection(self, fn) -> None:
        """Call `fn(change)` when the connection to the space changes, on the participant's
        thread: "disconnect" (it dropped; a participant at a URL reconnects), "reconnect" (it is
        back, with the same presence), "lost" (it is back, but the space could not resume the
        presence: `enter` enters again), "gone" (it did not come back within `reconnect_for`
        seconds, or does not try: close the environment)."""
        self._connection_listeners.append(fn)

    def _connection(self, change: str) -> None:
        if self._closed:
            return
        if change == "disconnect":
            import asyncio

            if self._gone_timer is not None:
                self._gone_timer.cancel()
            delay = self.reconnect_for if self.reconnect_for is not None else 0.0
            self._gone_timer = asyncio.get_running_loop().call_later(delay, self._gone)
        elif change == "lost":
            # Told once it is back (reconnect): entering again before the participant has sent
            # what was waiting would send the new join twice.
            self._presence_lost = True
            self._end_waits("restarted", "the space restarted while it was under way")
            return
        elif change == "reconnect":
            if self._gone_timer is not None:
                self._gone_timer.cancel()
                self._gone_timer = None
            if self._presence_lost:
                self._presence_lost, change = False, "lost"
        self._tell_connection(change)

    def _gone(self) -> None:
        self._gone_timer = None
        if self._closed or self.participant.participant.connected:
            return
        self._end_waits("closed", "the connection to the space ended before its outcome came")
        self._tell_connection("gone")

    def _tell_connection(self, change: str) -> None:
        for fn in list(self._connection_listeners):
            try:
                fn(change)
            except Exception as error:
                print(f"connection listener: {type(error).__name__}: {error}", file=sys.stderr)

    def on_outcome(self, fn) -> None:
        """Call `fn(outcome, verb)` with the outcome of every action of this participant."""
        self._outcome_listeners.append(fn)

    def _entry(self, entry) -> None:
        for fn in list(self._listeners):
            try:
                fn(entry)
            except Exception as error:  # a listener's error must not stop the others
                print(f"space listener: {type(error).__name__}: {error}", file=sys.stderr)

    def _outcome(self, outcome: Outcome, verb: str) -> None:
        self.outcomes.append(outcome)
        for fn in list(self._outcome_listeners):
            try:
                fn(outcome, verb)
            except Exception as error:
                print(f"outcome listener: {type(error).__name__}: {error}", file=sys.stderr)

    def _tell_to(self, url, token):
        """What the environment tells by itself goes where the run listens (runtime/task/inbound.py)."""
        kind = f"{self.kind}.told"

        def deliver(entry):
            if entry.get("type") != kind:
                return
            data = entry.get("data") or {}
            body = json.dumps({"token": token, "content": data.get("content"), "source": data.get("source")}).encode()

            def send():
                try:
                    request = urllib.request.Request(url, data=body, method="POST",
                                                     headers={"content-type": "application/json"})
                    urllib.request.urlopen(request, timeout=20).read()
                except Exception:
                    pass

            threading.Thread(target=send, daemon=True, name="space-tells").start()

        if self._tells is None:
            self._tells = deliver
            self.listen(deliver)
        return {"tells": True}


class _ObjectWorker:
    """An environment object of this process with the runtime's interface, as the translation
    layer's worker."""

    def __init__(self, environment):
        self.environment = environment
        self.endpoint = None

    def describe(self) -> dict:
        describe = getattr(self.environment, "describe", None)
        if callable(describe):
            return describe()
        self.environment.tools()
        return {"protocol_version": 1, "name": getattr(self.environment, "name", "environment"), "tools": [],
                "methods": sorted(getattr(self.environment, "methods", ()))}

    def reset(self, task, seed):
        return self.environment.reset(task, seed)

    def call(self, name, /, **arguments):
        return self.environment.call(name, **arguments)

    def managed_call(self, name, /, *, approval_key, **arguments):
        return self.environment.managed_call(name, approval_key=approval_key, **arguments)

    def sensitive_approval(self, op, *, approval_key, **arguments):
        return self.environment.sensitive_approval(op, approval_key=approval_key, **arguments)


def _environment(observation: dict) -> dict:
    for thing in (observation.get("structure") or {}).get("things") or []:
        if thing.get("id") == "environment":
            return thing
    return {}


def _images(observation: dict, kind) -> dict:
    images = {}
    prefix = f"{kind}." if kind else ""
    for name, form in (observation.get("forms") or {}).items():
        if prefix and name.startswith(prefix) and form.get("media", "").startswith("image/"):
            images[name[len(prefix):]] = f"data:{form['media']};base64,{form.get('data', '')}"
    return images


def _report(observation: dict, kind) -> dict:
    """The worker's observe answer, as it gave it."""
    thing = _environment(observation)
    report = dict(thing.get("report") or {})
    images = _images(observation, kind)
    order = thing.get("keys") or [*report, "images"]
    full = {**report, "images": images}
    return {key: full[key] for key in order if key in full}


def outcome_message(outcome: Outcome) -> dict:
    """An outcome as the space gave it (its message without `type`): id, end, result, reason
    (code, text, data), effects, events, known, unconfirmed and seq, those it has."""
    return {key: value for key, value in outcome.raw.items() if key != "type"}


def _unknown(wait: dict, code: str, text: str, data=None) -> Outcome:
    """An unknown outcome of an attempt whose outcome did not come: what is known of it (the
    space accepted it, when it said so) and what is not."""
    accepted = bool(wait["updates"])
    reason = {"code": code, "text": f"{text} (its ID is {wait['id']})", **({"data": data} if data is not None else {})}
    return Outcome.of({"type": "outcome", "id": wait["id"], "end": "unknown", "reason": reason,
                       **({"known": {"accepted": True}} if accepted else {}),
                       "unconfirmed": ["finished"] if accepted else ["delivered", "finished"]})


def _close_participant(participant) -> None:
    """Close a participant and the event loop it ran on (not from that loop's own thread)."""
    loop = getattr(participant, "_loop", None)
    try:
        participant.close()
    except Exception:
        pass
    _finish_loop(loop)


def _finish_loop(loop) -> None:
    """Close the event loop of a participant that was closed. SyncParticipant.close stops its
    loop and leaves it open, its connection's reader still waiting; left so, both are reported
    (ResourceWarning, "Task was destroyed but it is pending!") whenever they are collected, on
    the stderr of whatever runs then. What is left is cancelled and the loop closed."""
    import asyncio

    if loop is None or loop.is_closed() or loop.is_running():
        return   # (a loop that did not stop in time keeps running on its own thread)
    try:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.close()
    except RuntimeError:
        pass   # called from a thread that runs a loop of its own: left as it was


def _stop(child, tree=None) -> None:
    try:
        if child.stdin:
            child.stdin.close()
    except Exception:
        pass
    try:
        child.wait(15)
    except subprocess.TimeoutExpired:
        if tree is not None:
            tree.terminate(force=True)
        else:
            child.kill()
            child.wait(5)
    finally:
        try:
            if tree is not None:
                try:
                    tree.terminate(force=False)
                finally:
                    tree.close()
        finally:
            try:
                if child.stdout:
                    child.stdout.close()
            except Exception:
                pass


def decode_data(form: dict) -> bytes:
    return base64.b64decode(form.get("data", ""))
