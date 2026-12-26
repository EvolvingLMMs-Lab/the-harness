"""The host's decision tick. A session owns one transport until its worker returns."""

from copy import deepcopy
from contextlib import contextmanager
import inspect
import math
import threading
import time
import uuid

from harness.core.http import Preempted, RequestCancellation
from harness.runtime.decision.model import ChatModel, ChatReply


def complete_options(chat, cancellation, tools=None) -> dict:
    """Build keyword arguments (`cancellation`, `tools`) accepted by `chat.complete`, supporting
    both `ChatModel` instances and duck-typed wrapper models consistently across main and role
    thoughts."""
    options = {}
    if isinstance(chat, ChatModel):
        options["cancellation"] = cancellation
        if tools is not None:
            options["tools"] = tools
        return options
    try:
        params = inspect.signature(chat.complete).parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if "cancellation" in params or has_var_kw:
            options["cancellation"] = cancellation
        if tools is not None and ("tools" in params or has_var_kw):
            options["tools"] = tools
    except (TypeError, ValueError):
        pass
    return options


class ThoughtCancelled(Exception):
    pass


class Thought:
    def __init__(self, role, trigger, chat, system, messages, *, timeout,
                 revision=0, origin=None, owner=None, call=None, invoke=None, account=None, source=None,
                 world_model=None, tools=None):
        self.id = uuid.uuid4().hex
        self.role, self.trigger = role, trigger
        self.origin, self.owner, self.revision, self.call = origin, owner, revision, call
        self.chat, self.system, self.messages = chat, system, deepcopy(messages)
        self.invoke = invoke
        self.tools = deepcopy(tools) if tools is not None else None
        # The spending account the call is charged to (spending.py).
        self.account, self.source = account, source
        # In an agent's world, what lets a model execute there (the agent package's world.Model): it is
        # asked before every request, and `execution` is the one that goes on.
        self.world_model, self.execution = world_model, None
        # None (or non-finite) timeout means no wall-clock deadline (unlimited interactive turn).
        self.deadline = (
            time.monotonic() + max(0.0, float(timeout))
            if timeout is not None and math.isfinite(float(timeout))
            else None
        )
        self.cancellation = RequestCancellation()
        self.ready = threading.Event()
        self.reply, self.error, self.outcome = None, None, None
        self.cancelled, self.exited, self.started = False, False, False
        self.seconds = 0.0

    def back(self, timeout=None):
        return self.ready.wait(timeout)

    def wait(self):
        self.ready.wait()
        if self.cancelled:
            raise ThoughtCancelled(self.error or "The thought was superseded")
        if self.error is not None:
            raise self.error
        return self.reply

    def cancel(self, reason="The thought was superseded"):
        if not self.cancelled:
            self.cancelled = True
            self.error = ThoughtCancelled(reason)
            if self.execution is not None:
                self.world_model.stop(self.execution)
            self.cancellation.cancel()
            self.ready.set()

    def _began(self, execution):
        self.execution = execution
        if self.cancelled:
            self.world_model.stop(execution)

    def execute(self, chat, system, messages, **options):
        """Have `chat` execute once. SpendingLimit when the quota of the agent's world is used up."""
        if self.world_model is not None:
            return self.world_model.complete(chat, system, messages, on_begin=self._began, **options)
        return chat.complete(system, messages, **options)

    def complete(self):
        self.cancellation.check()
        started = time.monotonic()
        reply = self._complete()
        elapsed = round(max(0.0, time.monotonic() - started), 2)
        if self.account is not None and reply is not None:
            raw_seconds = getattr(reply, "seconds", None)
            usage = dict(reply.usage or {})
            if raw_seconds is not None and float(raw_seconds) > 0:
                usage["seconds"] = float(raw_seconds)
            elif "seconds" not in usage or usage["seconds"] is None or float(usage["seconds"] or 0) <= 0:
                usage["seconds"] = elapsed
            self.account.charge(self.chat, usage, self.source)
        return reply

    def _complete(self):
        if self.invoke is not None:
            return self.invoke(self)
        options = complete_options(self.chat, self.cancellation, self.tools)
        reply = self.execute(self.chat, self.system, self.messages, **options)
        if isinstance(reply, ChatReply):
            return reply
        return ChatReply(reply.text, usage=getattr(reply, "usage", None) or {},
                         response_id=getattr(reply, "response_id", None), seconds=getattr(reply, "seconds", 0.0),
                         reasoning=getattr(reply, "reasoning", ""),
                         reasoning_details=getattr(reply, "reasoning_details", None),
                         tool_calls=list(getattr(reply, "tool_calls", None) or ()))


class ThoughtQueue:
    """A condition-driven tick for decisions. Network workers only post exit receipts."""

    def __init__(self, condition, *, on_exit=None, trace=None):
        self.changed, self.on_exit, self.trace = condition, on_exit, trace
        self.pending = []
        self.active = self.receipt = self.thread = None
        self.closed = False

    def wake(self):
        with self.changed:
            if self.thread is None and not self.closed:
                self.thread = threading.Thread(target=self._tick, name="decision-tick", daemon=True)
                self.thread.start()
            self.changed.notify_all()

    def submit(self, thought):
        with self.changed:
            if self.closed:
                thought.cancel("The session has ended")
                return
            self.pending.append(thought)
            self._emit("thought_queued", thought)
            self.wake()

    def cancel_where(self, predicate, reason):
        with self.changed:
            for thought in [self.active, *self.pending]:
                if thought is not None and predicate(thought) and not thought.cancelled:
                    thought.cancel(reason)
                    self._emit("thought_cancelled", thought, reason=reason)
            self.changed.notify_all()

    def close(self):
        with self.changed:
            self.closed = True
            self.cancel_where(lambda thought: True, "The session has ended")

    def _emit(self, event, thought, **detail):
        if self.trace is not None:
            self.trace.emit(event, thought=thought.id, role=thought.role, trigger=thought.trigger,
                            owner=thought.owner, origin=thought.origin,
                            revision=thought.revision, **detail)

    def _tick(self):
        with self.changed:
            try:
                while True:
                    if self.receipt is not None:
                        thought, self.receipt = self.active, None
                        self.active = None
                        thought.exited = True
                        self._emit("thought_exited", thought, seconds=thought.seconds, cancelled=thought.cancelled,
                                   usage=thought.reply.usage if thought.reply is not None else None,
                                   **({"result": thought.reply.text} if thought.reply is not None and thought.role != "main" else {}),
                                   **({"error": str(thought.error)} if thought.error is not None else {}))
                        try:
                            if self.on_exit is not None:
                                self.on_exit(thought)
                        except Exception as error:
                            thought.error = error
                            self._emit("thought_failed", thought, error=f"{type(error).__name__}: {error}")
                        finally:
                            thought.ready.set()
                            self.changed.notify_all()
                    if self.closed and self.active is None:
                        return
                    now = time.monotonic()
                    self.cancel_where(lambda thought: thought.deadline is not None and thought.deadline <= now,
                                      "Model transport deadline expired")
                    self.pending[:] = [thought for thought in self.pending if not thought.cancelled]
                    if self.active is None and self.pending:
                        # The model's decisions and synchronous role requests precede the observer.
                        thought = min(self.pending, key=lambda item: (item.role == "observer", item.role != "main"))
                        self.pending.remove(thought)
                        self.active = thought
                        thought.started = True
                        deadline_in = round(max(0.0, thought.deadline - now), 3) if thought.deadline is not None else None
                        self._emit("thought_started", thought, deadline_in=deadline_in)
                        threading.Thread(target=self._transport, args=(thought,), name="model-transport",
                                         daemon=True).start()
                    deadlines = [item.deadline for item in [self.active, *self.pending]
                                 if item is not None and not item.cancelled and item.deadline is not None]
                    self.changed.wait(max(0.0, min(deadlines) - time.monotonic()) if deadlines else None)
            except Exception as fatal:
                # Never leave callers deadlocked waiting on thought.ready if the dispatcher fails.
                for item in [self.active, *self.pending]:
                    if item is not None and not item.ready.is_set():
                        if item.error is None:
                            item.error = fatal
                        item.exited = True
                        item.ready.set()
                self.pending.clear()
                self.active = None
                self.receipt = None
                self.thread = None
                self.changed.notify_all()
                raise

    @contextmanager
    def _span(self, thought):
        if self.trace is None or thought.role == "main":
            yield
            return
        identifier = uuid.uuid4().hex
        lane = {"reflection": "model", "verifier": "verifier", "observer": "observer"}.get(thought.role, "service")
        self.trace.emit("span_start", id=identifier, lane=lane, name=getattr(thought.chat, "model", thought.role),
                        thought=thought.id, role=thought.role, reason=thought.trigger, parent=None)
        try:
            yield
        finally:
            self.trace.emit("span_end", id=identifier)

    def _transport(self, thought):
        began = time.monotonic()
        reply, error = None, None
        try:
            with self._span(thought):
                reply = thought.complete()
        except Preempted:
            error = ThoughtCancelled("The model transport was interrupted")
        except Exception as failure:
            error = failure
        finally:
            with self.changed:
                thought.seconds = time.monotonic() - began
                thought.reply = reply
                if not thought.cancelled:
                    if thought.deadline is not None and time.monotonic() >= thought.deadline:
                        thought.cancel("Model transport deadline expired")
                        self._emit("thought_cancelled", thought, reason="Model transport deadline expired")
                    else:
                        thought.error = error
                self.receipt = thought.id
                self.changed.notify_all()


def think(chat, system: str, messages: list, *, role="reflection", trigger="reflect", trace=None):
    """Use the same dispatcher for offline proposals and session-bound reflection."""
    if getattr(chat, "thinks", False):
        return chat.complete(system, messages)
    queue = ThoughtQueue(threading.Condition(), trace=trace)
    try:
        thought = Thought(role, trigger, chat, system, messages, timeout=300)
        queue.submit(thought)
        return thought.wait()
    finally:
        queue.close()
