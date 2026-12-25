"""What is done with the executions of the Agent that go on: the walk of each tick, and each wake.

A tick and a wake are executions that go on (`UnfinishedExecution`), each step of them a change of the world of its own. A step that fails
leaves the others as they are. Ticks are walked one after another, in the order of their events, in the thread that has the event occur; a
tick that an action of another causes waits until that one is over. So the blackboard is of one tick at a time. Each wake has a thread
of its own, and nothing waits for it but until it is known whether the model begins.

A node that is triggered is recorded, and its thresholds change, before anything is done for it, in one step (`trigger`). When that is over,
one more step puts the result into the record (`conclude`); for a wake that is at its end, and there a node grows and it is judged whether
the model was due to be woken. That is done only after a wake that ended with `DONE`: of any other it is not known what the model
would have done. After every record it is looked whether the node is to be split (`growth`)."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

from harness_agent.agent import behavior_tree, context, growth, nodes
from harness_agent.agent.context import CONTEXTS, TICK
from harness_agent.agent.nodes import CONCLUDE, MEASURE, SPLIT, TRIGGER, WAKE
from harness_agent.agent.tick import FAILURE, RUNNING, SUCCESS, Node, Tick, read_tree, signals_asked_for, walk
from harness_agent.agent.wake import DONE, FAILED, INTERRUPTED, NOT_BEGUN, STOPPED, Ask, Wake, given, shown
from harness_agent.world import Call, ModelExecution, Refused, UnfinishedExecution, World, WorldError
from harness_agent.world.programs import shortened

_LOG = logging.getLogger(__name__)
AGENT = "/Agent"


class AgentExecutions:
    """Given to `open_world` as `go_on`. `ask` has the model execute (`wake.Ask`). `on_end(wake)` is given each wake that ends, in its
    thread, when its context is gone.

    With a world that was open before, `resume` is called before `World.begin`. Before the world is closed, `close`."""

    def __init__(self, ask: Ask, *, on_end: Callable[[Wake], Any] | None = None) -> None:
        self._ask, self._on_end = ask, on_end
        self._lock = threading.Lock()
        self._ahead: deque[UnfinishedExecution] = deque()  # ticks that are not walked yet
        self._walking = False
        self._beginning: Wake | None = None  # by the action that is being done
        self._left: frozenset[int] = frozenset()  # what was unfinished when the world was opened
        self._closed = False
        self._wakes: dict[Wake, threading.Thread] = {}

    def __call__(self, execution: UnfinishedExecution) -> None:
        """Take an execution that goes on."""
        if execution.record.path != AGENT or execution.record.program not in (TICK, WAKE):
            raise ValueError(f"{execution.record.program!r} of {execution.record.path!r} is no execution of the Agent that goes on")
        if execution.record.program == TICK:
            self._walk_in_turn(execution)
        elif self._beginning is None or self._beginning.execution is not None:
            self._interrupt(execution)
        else:
            self._begin(self._beginning, execution)

    def resume(self, world: World) -> None:
        """What was not over when the world was closed: a wake ends, and so does a tick whose walk had begun. A tick that was still to be
        walked is."""
        left = world.unfinished()
        self._left = frozenset(one.number for one in left)
        own = [one for one in left if one.record.path == AGENT and one.record.program in (TICK, WAKE)]
        for execution in own:
            if execution.record.program == WAKE:
                self._interrupt(execution)
        for execution in own:
            if execution.record.program == TICK and execution.handed_over:  # the others are handed over by `World.begin`
                self(execution)

    def close(self) -> None:
        """No step follows any more in this opening of the world. A model that is executing is stopped."""
        self._closed = True
        for wake in self.wakes:
            self.stop(wake)

    @staticmethod
    def stop(wake: Wake) -> None:
        """Stop a wake, whether the model is executing or a call is being made: that call is brought to its end, and nothing follows."""
        wake.stopping = "stopped"  # before the execution is read: one that begins now sees it
        if wake.model_execution is not None and wake.execution.world.model is not None:
            wake.execution.world.model.stop(wake.model_execution)

    @property
    def wakes(self) -> list[Wake]:
        """Those that go on."""
        with self._lock:
            return list(self._wakes)

    def wait(self, wake: Wake, timeout: float | None = None) -> bool:
        """Until a wake has ended; whether it has."""
        with self._lock:
            thread = self._wakes.get(wake)
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    # Ticks.

    def _walk_in_turn(self, execution: UnfinishedExecution) -> None:
        with self._lock:
            self._ahead.append(execution)
            if self._walking:
                return
            self._walking = True
        try:
            while True:
                with self._lock:
                    if not self._ahead or self._closed:
                        self._walking = False
                        return
                    execution = self._ahead.popleft()
                try:
                    self._walk(execution)
                except Exception:
                    if not self._closed:
                        _LOG.exception("tick %d was not walked to its end", execution.number)
        except BaseException:
            self._walking = False
            raise

    def _walk(self, execution: UnfinishedExecution) -> None:
        world, tick = execution.world, Tick(execution)
        try:
            if execution.number in self._left and self._was_walked(execution):
                self._interrupt(execution)
                return
            root = self._tree(execution)
            now = world.time()
            tick.situation = execution.call(".", MEASURE, {
                "came": execution.value, "signals": signals_asked_for(root),
                "nodes": [node.path for node in root.each() if node.condition and node.computed_until < now]})
            tick.result = walk(self._tree(execution), tick.situation, lambda node, inside: self._triggered(tick, node, inside))
            execution.end(tick.told())
        finally:
            tick.over.set()

    @staticmethod
    def _tree(execution: UnfinishedExecution) -> Node:
        return read_tree(execution.world, execution.world.resolve(behavior_tree.NAME, execution.object))

    @staticmethod
    def _was_walked(execution: UnfinishedExecution) -> bool:
        return any(isinstance(one.cause, Call) and one.cause.number == execution.number
                   for one in execution.world.executions(execution.number, object=execution.object, program=MEASURE))

    def _triggered(self, tick: Tick, node: Node, inside: Callable[[], str] | None) -> str:
        """Carry out a node whose condition holds: do the action of a leaf, or walk the nodes `inside`. While the program that a leaf called
        before goes on the node is running; its action does not begin, and it is not triggered."""
        if node.kind == nodes.LEAF and node.action["kind"] == nodes.CALL and self._goes_on(tick, node.action):
            return RUNNING
        told: dict[str, Any] = {"node": node.path, "result": RUNNING}
        if inside is None:
            tick.triggered.append(told)
        trigger, result = None, {"calls": []}
        try:
            trigger = tick.execution.call(".", TRIGGER, {"node": node.path})
            told["result"] = self._act(tick, node, trigger, told, result) if inside is None else inside()
        except WorldError as err:
            told |= {"result": FAILURE, "reason": str(err)}
            result["reason"] = str(err)
        if str(tick.number) in tick.execution.content()[CONTEXTS]:  # what was written for a wake that did not follow
            tick.execution.revise(lambda content: context.drop(content, tick.number))
        if trigger is not None and "wake" not in told:  # a wake goes on, and has the rest done at its end
            tick.execution.call(".", CONCLUDE, {"record": trigger["record"], "result": result | {"returned": told["result"]}})
            self._split(tick.execution, node.path)
        return told["result"]

    def _act(self, tick: Tick, node: Node, trigger: dict[str, Any], told: dict[str, Any], result: dict[str, Any]) -> str:
        """Do the action of a leaf. `result` is what is recorded of it, and stays as far as it got if the action fails."""
        action = node.action
        if action["kind"] == nodes.NOTHING:
            return SUCCESS
        if action["kind"] == nodes.WAKE_MODEL:
            told["wake"] = self._wake(tick, node, trigger, result)
            return SUCCESS
        made = {name: action[name] for name in ("path", "program", "arguments")} | {"path": _whole_path(tick.execution, action["path"])}
        try:
            self._call_once(tick, action)
        except WorldError as err:
            result["calls"] = shortened([made | {"failed": str(err)}])
            raise
        result["calls"] = shortened([made])
        return RUNNING if self._goes_on(tick, action) else SUCCESS

    @staticmethod
    def _goes_on(tick: Tick, call: Mapping[str, Any]) -> bool:
        """Whether an execution goes on that the same call of a node began."""
        execution, world, arguments = tick.execution, tick.execution.world, shortened(call["arguments"])
        try:
            obj = world.resolve(_from_here(execution, call["path"]))
        except WorldError:
            return False
        return any(one.object == obj and (one.record.program, one.record.arguments) == (call["program"], arguments)
                   and isinstance(one.record.cause, Call)
                   and (one.record.cause.object, one.record.cause.program) == (execution.object, TICK) for one in world.unfinished())

    @staticmethod
    def _call_once(tick: Tick, call: Mapping[str, Any]) -> None:
        path = _from_here(tick.execution, call["path"])
        if call["program"] in nodes.STEPS and tick.execution.id(path) == tick.execution.object.id:
            raise Refused(f"{call['program']!r} of the Agent is no action")
        tick.execution.call(path, call["program"], call["arguments"])

    @staticmethod
    def _split(execution: UnfinishedExecution, path: str) -> None:
        """Split a node of which there is one more record, if its records say so."""
        if (children := growth.parts(execution.world, path)) is not None:
            execution.call(".", SPLIT, {"node": path, "children": children})

    def _wake(self, tick: Tick, node: Node, trigger: dict[str, Any], result: dict[str, Any]) -> int:
        """Begin a wake for a node. Gives its number once the model has begun."""
        for call in node.action["before"]:
            self._call_once(tick, call)
        wake = self._beginning = Wake(tick, node.path, trigger["record"], trigger["condition"])
        try:
            tick.execution.call(".", WAKE, {"node": node.path, "record": wake.record})
        finally:
            self._beginning = None
        if not wake.begun:
            result["ended"] = NOT_BEGUN
            raise Refused(wake.reason or "the model did not begin")
        return wake.execution.number

    # Wakes.

    def _begin(self, wake: Wake, execution: UnfinishedExecution) -> None:
        wake.execution = execution
        known = threading.Event()  # whether the model begins
        thread = threading.Thread(target=self._execute, args=(wake, known), name=f"wake {execution.number}", daemon=True)
        with self._lock:
            self._wakes[wake] = thread
        thread.start()
        known.wait()

    def _execute(self, wake: Wake, known: threading.Event) -> None:
        """A wake from its beginning to its end."""
        try:
            wake.ended, wake.reason = self._ask_and_call(wake, known)
            if self._closed:  # it ends when the world is opened again
                return
            if wake.begun:
                wake.tick.over.wait()  # then it is known which nodes were triggered
                wake.changed = self._changed_by(wake) if wake.calls else []
                self._conclude(wake)
                self._split(wake.execution, wake.node)
            else:
                wake.execution.revise(lambda content: context.drop(content, wake.execution.number))
            try:
                wake.execution.end(wake.told())
            except WorldError:  # the calls are more than one value can hold; the records of what they called stay
                wake.execution.end(wake.told() | {"calls": []})
            if wake.begun and self._on_end is not None:
                self._on_end(wake)
        except Exception:
            if not self._closed:
                _LOG.exception("wake %d was not brought to its end", wake.execution.number)
        finally:
            with self._lock:
                del self._wakes[wake]
            known.set()

    def _conclude(self, wake: Wake) -> None:
        """What is done when a wake has ended, as one change (`conclude` of the Agent). Whether a node grows is found by reading the tree, so if
        that has changed until the step is made it is found again."""
        world, settled = wake.execution.world, wake.ended == DONE
        given = {"record": wake.record, "node": wake.node, "changed": bool(wake.changed), "settled": settled,
                 "result": {"calls": shortened(wake.made), "ended": wake.ended, "reason": wake.reason}}
        while True:
            root = self._tree(wake.execution)
            grows = settled and not growth.handled(root, wake.tick.situation)
            node = {"node": growth.grown(world, wake, root), "beside": [one.path.rpartition("/")[2] for one in root.children]} if grows else None
            done = wake.execution.call(".", CONCLUDE, given | {"grown": node})
            if done is not None:
                wake.grown, wake.due = done["grown"], done["due"]
                return

    def _ask_and_call(self, wake: Wake, known: threading.Event) -> tuple[str, str | None]:
        """Give the model the context and make the calls it asks for, again and again. Gives how it ended, and why."""
        begun: list[ModelExecution] = []

        def on_begin(execution: ModelExecution) -> None:
            stop = wake.to_stop()
            wake.model_execution, wake.begun = execution, True
            begun.append(execution)
            known.set()
            if stop or wake.stopping:  # it was to stop just before this one began
                wake.stopping = stop or wake.stopping
                wake.execution.world.model.stop(execution)

        def call(asked: Any) -> dict[str, Any]:
            return self._make(wake, asked)

        try:
            while True:
                begun.clear()
                if why := wake.to_stop():
                    return STOPPED, why
                try:
                    reply = self._ask(wake.execution.content()[CONTEXTS][str(wake.execution.number)], on_begin=on_begin, call=call)
                except BaseException as err:  # an execution that is stopped raises what is no `Exception`
                    if why := wake.to_stop():
                        return STOPPED, why
                    return (FAILED if wake.begun else NOT_BEGUN), f"{type(err).__name__}: {err}"
                if self._closed:
                    return INTERRUPTED, None
                if not begun:
                    return (FAILED if wake.begun else NOT_BEGUN), "the execution of the model did not begin at the model of the world"
                if not reply.calls and not wake.to_stop():
                    return DONE, None
                for asked in reply.calls:
                    if wake.to_stop():
                        break
                    call(asked)
        finally:
            with wake.calling:  # one that is being made is brought to its end
                wake.over = True

    def _make(self, wake: Wake, call: Any) -> dict[str, Any]:
        """Make one call the model asks for and write it, with what came of it, to the context. Gives what was written."""
        call = call if isinstance(call, Mapping) else {}
        asked = {name: call.get(name) for name in ("path", "program")} | {"arguments": call.get("arguments") or {}}
        with wake.calling:
            why = ("the model did not begin" if not wake.begun else "the wake is over" if wake.over or self._closed
                   else f"the wake is to stop: {wake.to_stop()}" if wake.to_stop() else "")
            if why:
                return context.of_call(asked, failed=f"nothing was called, {why}")
            path = _whole_path(wake.execution, asked["path"])  # before the call: it can move the Agent
            entry = context.of_call(asked, failed=str(call["failed"])) if "failed" in call else self._call_for_model(wake, asked)
            number = wake.execution.number
            try:
                wake.execution.revise(lambda content: context.add(content, number, entry))
            except WorldError as err:  # it is more than a content can hold
                entry = context.of_call({name: asked[name] for name in ("path", "program")} | {"arguments": {}}, failed=f"it was called, but: {err}")
                wake.execution.revise(lambda content: context.add(content, number, entry))
            wake.calls.append(entry)
            wake.made.append({name: value for name, value in entry.items() if name != "from"} | {"path": path})
            return entry

    @staticmethod
    def _call_for_model(wake: Wake, asked: dict[str, Any]) -> dict[str, Any]:
        """Call what the model asks for. Gives the entry of the context."""
        try:
            path = _from_here(wake.execution, asked["path"])
            if asked["program"] in nodes.STEPS and wake.execution.id(path) == wake.execution.object.id:
                raise Refused(f"{asked['program']!r} of the Agent is called by no model")
            result = wake.execution.call(path, asked["program"], given(asked["arguments"]))
        except WorldError as err:
            return context.of_call(asked, failed=str(err))
        return context.of_call(asked, result=shown(result))

    @staticmethod
    def _changed_by(wake: Wake) -> list[str]:
        """The paths of the objects that were changed, created or removed by the calls of a wake and by what these called."""
        caused, changed = {wake.execution.number}, {}
        for one in wake.execution.world.executions(wake.execution.number):
            if isinstance(one.cause, Call) and one.cause.number in caused:
                caused.add(one.number)
                changed |= dict.fromkeys(change.path for change in one.changed)
        return list(changed)

    @staticmethod
    def _interrupt(execution: UnfinishedExecution) -> None:
        """End a tick or a wake that nobody goes on with. The records of what was triggered say so, with the calls the model had made."""
        entries = execution.content()[CONTEXTS].get(str(execution.number), [])
        calls = shortened([{name: value for name, value in entry.items() if name != "from"} for entry in entries if entry["from"] == "call"])
        for record in _open_records(execution):
            execution.call(".", CONCLUDE, {"record": record, "result": {"calls": calls, "ended": INTERRUPTED, "reason": None}})
        execution.revise(lambda content: context.drop(content, execution.number))
        told = {"tick": execution.value["tick"], "node": execution.value["node"]} if execution.record.program == WAKE else {}
        execution.end(told | {"ended": INTERRUPTED})


def _from_here(execution: UnfinishedExecution, path: Any) -> str:
    """The path from the top level. One that does not begin with `/` goes from the current location of the Agent."""
    if not isinstance(path, str) or not path:
        raise Refused("a path is text and is not empty")
    return path if path.startswith("/") else f"{execution.location().rstrip('/')}/{path}"


def _whole_path(execution: UnfinishedExecution, path: Any) -> Any:
    """The path from the top level of the object that a path leads to, for a record; of one that leads nowhere, as far as it is known."""
    try:
        path = _from_here(execution, path)
        return execution.path(path) or path
    except WorldError:
        return path


def _open_records(execution: UnfinishedExecution) -> list[str]:
    """The records of what a tick triggered, or of the trigger that began a wake, that have no result yet."""
    world = execution.world
    paths = [execution.value["record"]] if execution.record.program == WAKE else [
        one.result["record"] for one in world.executions(execution.number, object=execution.object, program=TRIGGER)
        if isinstance(one.cause, Call) and one.cause.number == execution.number]
    return [path for path in paths if world.content(world.resolve(path))["result"] is None]
