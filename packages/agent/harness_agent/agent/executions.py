"""What is done with the executions of the Agent that go on: the walk of each tick, and each wake.

A tick and a wake are executions that go on (`UnfinishedExecution`), each step of them a change of the world of its own. A step that fails
leaves the others as they are. Ticks are walked one after another, in the order of their events, in the thread that has the event occur; a
tick that an action of another causes waits until that one is over. So the blackboard is of one tick at a time. Each wake has a thread
of its own, and nothing waits for it but until it is known whether the model begins.

A node that is triggered is recorded, and its thresholds change, before anything is done for it, in one step (`trigger`). When that is over,
one more step puts the result into the record (`conclude`); for a wake that is at its end, however it ends. If the model has executed, which is
once something it put out was received, a node grows and it is judged whether the model was due to be woken.

After that the conditions are looked at that can be in order no longer (`_review`): those of the nodes whose thresholds changed, and those that
cover a new record. A tick does not begin to read the tree between a change of thresholds at the end of a wake and this: both are done
under one lock."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Mapping
from typing import Any

from harness_agent.agent import behavior_tree, context, growth, memory, nodes
from harness_agent.agent.context import ANSWERED, CONTEXTS, TICK
from harness_agent.agent.nodes import CONCLUDE, DETERMINE, MEASURE, SPLIT, TRIGGER, WAKE
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Records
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
        self._changing = threading.RLock()  # held while thresholds change and conditions are determined anew at the end of a wake or a tick
        self._records: Records | None = None  # read when they are needed for the first time
        self._brought = False  # whether the nodes have all the steps there are now (`_bring`)
        self._reviewed: set[str] = set()  # the leaves that were looked at in this opening of the world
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
        tick = Tick(execution)
        try:
            if execution.number in self._left and self._was_walked(execution):
                self._interrupt(execution)
                return
            with self._changing:
                self._bring(execution)
                root = self._tree(execution)
            wakes = {str(wake.execution.number): self._calls(wake.execution) for wake in self.wakes if wake.execution is not None}
            tick.situation = execution.call(".", MEASURE, {"came": execution.value, "signals": signals_asked_for(root), "wakes": wakes})
            tick.result = walk(root, tick.situation, lambda node, inside: self._triggered(tick, node, inside))
            execution.revise(lambda content: context.drop(content, tick.number))  # the wakes have what was written for them
            with self._changing:
                self._review(execution, {told["node"] for told in tick.triggered}, tick.records)
            execution.end(tick.told())
        finally:
            tick.over.set()

    @staticmethod
    def _tree(execution: UnfinishedExecution) -> Node:
        return read_tree(execution.world, execution.world.resolve(behavior_tree.NAME, execution.object))

    def _bring(self, execution: UnfinishedExecution) -> None:
        """In a world that began with an earlier version, have the first node, and those that grew and wake the model, write all that the first node
        writes now. One that the model added stays as it is. And a node that the tree began with, when what judges whatever came began with a
        threshold that not all of it reached, has that begin anew, once. That is looked at once after the world was opened."""
        if self._brought:
            return
        root = self._tree(execution)
        without = {node.path: before for node in root.each() if nodes.wakes({"kind": node.kind, "action": node.action})
                   and (before := behavior_tree.with_every_step(node.action["before"])) is not None}
        if without:
            for path in ({root.children[-1].path} | self._grown(execution)) & set(without):
                execution.call(".", DETERMINE, {"node": path, "before": without[path]})
        anew = {node.path: condition for node in root.each() if node.kind == nodes.LEAF and (condition := behavior_tree.begun_anew(
            node.condition, lambda place, path=node.path: execution.world.drawn(f"{path} anew {place}"))) is not None}
        for path in self._begun_harder(execution, root.path, set(anew)) if anew else ():
            execution.call(".", DETERMINE, {"node": path, "condition": anew[path]})
        self._brought = True

    @staticmethod
    def _begun_harder(execution: UnfinishedExecution, root: str, among: set[str]) -> set[str]:
        """Which of these paths are of nodes that the tree began with, of which a judgment of whatever came did not hold for all of it from the beginning, and
        whose condition nobody determined since. If it was all right at first, or was determined, what it is now is what somebody made it."""
        world = execution.world
        planted = {one.number for one in world.executions(object=world.resolve(behavior_tree.NAME, execution.object), program="plant")}
        begun = {f"{root}/{one.result}": one.arguments["content"]["condition"] for one in world.executions(object=world.resolve(root), program="insert")
                 if f"{root}/{one.result}" in among and isinstance(one.cause, Call) and one.cause.number in planted}
        return {path for path, condition in begun.items() if behavior_tree.begun_anew(condition, lambda _place: 0.0) is not None and not any(
            "condition" in one.arguments for one in world.executions(object=world.resolve(path), program=DETERMINE))}

    @staticmethod
    def _grown(execution: UnfinishedExecution) -> set[str]:
        """The paths of all nodes that grew, and of the parts that these were split into."""
        world = execution.world
        paths = {one.result for one in world.executions(object=world.resolve(behavior_tree.NAME, execution.object), program="grow") if one.result}
        for one in world.executions(program=SPLIT):  # in their order: a part can be split again
            if one.path in paths:
                paths |= {change.path for change in one.changed if change.how == "created"}
        return paths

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
        trigger, result = None, {"calls": [], "failed": 0, "changed_by": []} if inside is None else {}
        try:
            trigger = tick.execution.call(".", TRIGGER, {"node": node.path})
            tick.records.append(trigger["record"])
            told["result"] = self._act(tick, node, trigger, told, result) if inside is None else inside()
        except WorldError as err:
            told |= {"result": FAILURE, "reason": str(err)}
            result["reason"] = str(err)
        if trigger is not None and "wake" not in told:  # a wake goes on, and has the rest done at its end
            tick.execution.call(".", CONCLUDE, {"record": trigger["record"], "result": result | {"returned": told["result"]}})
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
        [last] = tick.execution.world.executions(latest_first=True, limit=1)
        try:
            self._call_once(tick, action)
        except WorldError as err:
            result |= {"calls": shortened([made | {"failed": str(err)}]), "failed": 1}
            raise
        result |= {"calls": shortened([made]), "changed_by": _changed_by(self._calls(tick.execution, after=last.number))}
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

    def _wake(self, tick: Tick, node: Node, trigger: dict[str, Any], result: dict[str, Any]) -> int:
        """Begin a wake for a node. Gives its number once the model has begun."""
        for call in node.action["before"]:
            self._call_once(tick, call)
        tick.execution.call(".", CONCLUDE, {"record": trigger["record"]})  # before the model begins: it is there however the wake ends
        wake = self._beginning = Wake(tick, node.path, trigger["record"], trigger["condition"])
        try:
            tick.execution.call(".", WAKE, {"node": node.path, "record": wake.record, "condition": wake.condition})
        finally:
            self._beginning = None
        if not wake.begun:
            result |= {"ended": NOT_BEGUN, "executed": False}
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
                self._conclude(wake)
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
        that has changed until the step is made it is found again. Then the conditions are looked at."""
        world = wake.execution.world
        by = _changed_by(self._calls(wake.execution)) if wake.calls else []
        wake.changed = list(dict.fromkeys(path for one in by for how in memory.CHANGES for path in one.get(how, ())))
        given = {"record": wake.record, "node": wake.node, "changed": bool(wake.changed), "settled": wake.answered,
                 "result": {"calls": shortened(wake.made), "failed": sum("failed" in one for one in wake.made), "changed_by": by,
                            "ended": wake.ended, "reason": wake.reason, "executed": wake.answered, "said": wake.said}}
        with self._changing:
            done = None
            while done is None:
                root, node = self._tree(wake.execution), None
                if wake.answered and not growth.handled(root, wake.tick.situation):
                    leaf = growth.grown(world, wake, root, self._recorded(wake.execution))
                    again = growth.there_again(world, wake, root, leaf, self._recorded(wake.execution), lambda: self._grown(wake.execution))
                    node = ({"node": leaf} if again is None else dict(zip(("again", "condition"), again))) | {
                        "beside": [one.path.rpartition("/")[2] for one in root.children]}
                done = wake.execution.call(".", CONCLUDE, given | {"grown": node})
            wake.grown, wake.due = done["grown"], done["due"]
            self._review(wake.execution, {wake.node}, [wake.record])

    def _review(self, execution: UnfinishedExecution, changed: set[str], records: list[str]) -> None:
        """Have the condition of each leaf determined anew that does not hold for the records any more (`growth.determined`). Looked at are the leaves
        whose thresholds have `changed`, those that cover one of the new `records`, and those that were not looked at yet."""
        world, recorded = execution.world, self._recorded(execution)
        names = [path.rpartition("/")[2] for path in records]
        points = [point for name in names if (point := recorded.add(name)) is not None]
        root = self._tree(execution)
        ahead = deque(node.path for node in root.each() if node.kind == nodes.LEAF and node != root.children[-1] and (
            node.path in changed or node.path not in self._reviewed or any(nodes.holds(node.condition, point.situation()) for point in points)))
        while ahead:
            path = ahead.popleft()
            self._reviewed.add(path)
            while True:
                node = next(node for node in root.each() if node.path == path)
                found = growth.determined(world, root, node, recorded, self._own_outcome(execution, node))
                if found is None:
                    break
                split = isinstance(found, tuple)
                execution.call(".", *((SPLIT, {"node": path, "children": list(found)}) if split else (DETERMINE, {"node": path, "condition": found})))
                root = self._tree(execution)
                if split:
                    ahead += [f"{path}/{number}" for number in range(1, len(found) + 1)]
                    break

    def _recorded(self, execution: UnfinishedExecution) -> Records:
        if self._records is None:
            self._records = Records(execution.world, execution.world.resolve(memory.NAME, execution.object))
        return self._records

    def _own_outcome(self, execution: UnfinishedExecution, node: Node) -> Outcome | None:
        """What the action of a node always comes to, None if it wakes the model. A program that it calls changes something, unless it never has so
        far."""
        if node.action["kind"] == nodes.WAKE_MODEL:
            return None
        if node.action["kind"] == nodes.NOTHING:
            return CHANGED_NOTHING
        done = self._recorded(execution).of_node(node.path)
        return frozenset({(_whole_path(execution, node.action["path"]), node.action["program"])}) if done is None else done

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
                    if getattr(err, "model_answered", False):
                        self._answered(wake)
                    if why := wake.to_stop():
                        return STOPPED, why
                    return (FAILED if wake.begun else NOT_BEGUN), f"{type(err).__name__}: {err}"
                if begun:
                    self._answered(wake)
                    wake.said = wake.said or bool(reply.text.strip())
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

    @staticmethod
    def _answered(wake: Wake) -> None:
        """Something the model put out was received. That is kept in the world, for when it is closed before the end of the wake."""
        if wake.begun and not wake.answered:
            wake.execution.revise(lambda content: context.answered(content, wake.execution.number))
            wake.answered = True

    def _make(self, wake: Wake, call: Any) -> dict[str, Any]:
        """Make one call the model asks for and write it, with what came of it, to the context. Gives what was written."""
        call = call if isinstance(call, Mapping) else {}
        asked = {name: call.get(name) for name in ("path", "program")} | {"arguments": call.get("arguments") or {}}
        with wake.calling:
            if not wake.over and not self._closed:
                self._answered(wake)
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
    def _calls(execution: UnfinishedExecution, after: int | None = None) -> list[dict[str, Any]]:
        """The calls that a wake or a tick has made until now, as the world recorded them, each with the paths of the objects that were `created`,
        `changed` or `removed` by it and by what it called. `after` is the number of an execution before the first of them, if it is not the one
        that makes them."""
        calls, found = {}, []  # of each execution, the call that led to it
        for one in execution.world.executions(execution.number if after is None else after):
            if not isinstance(one.cause, Call) or one.cause.number != execution.number and one.cause.number not in calls:
                continue
            if one.cause.number == execution.number:
                found.append({"path": one.path, "program": one.program, "arguments": one.arguments})
            call = calls[one.number] = calls.get(one.cause.number, found[-1])
            for change in one.changed:
                if change.path not in (paths := call.setdefault(change.how, [])):
                    paths.append(change.path)
        return found

    def _interrupt(self, execution: UnfinishedExecution) -> None:
        """End a tick or a wake that nobody goes on with. The records of what was triggered say so, and with a wake all is done that is done at
        the end of one."""
        told = {}
        for record in _open_records(execution):
            if execution.record.program == WAKE:
                self._conclude(_left_wake(execution))
            else:
                execution.call(".", CONCLUDE, {"record": record, "result": {"calls": [], "ended": INTERRUPTED, "reason": None}})
        if execution.record.program == WAKE:
            told = {"tick": execution.value["tick"], "node": execution.value["node"]}
        execution.revise(lambda content: context.drop(content, execution.number))
        execution.end(told | {"ended": INTERRUPTED})


def _changed_by(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Of some calls (`AgentExecutions._calls`) those by which objects changed, without their arguments."""
    return [{name: value for name, value in one.items() if name != "arguments"} for one in calls if set(memory.CHANGES) & set(one)]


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


def _left_wake(execution: UnfinishedExecution) -> Wake:
    """A wake that went on when the world was closed, from what the world has of it: the situation from the record of the trigger; the node with
    its condition then from what was handed over with the execution; the calls, and whether the model had answered, from the content of the
    Agent; and where a call that succeeded led to from its own record."""
    world, value, own = execution.world, execution.value, execution.content()
    [begun] = world.executions(value["tick"] - 1, limit=1)
    tick = Tick(UnfinishedExecution(world, begun, None, True), situation=world.content(world.resolve(value["record"]))["situation"])
    wake = Wake(tick, value["node"], value["record"], value["condition"], execution, begun=True, answered=execution.number in own[ANSWERED], ended=INTERRUPTED)
    wake.calls = [entry for entry in own[CONTEXTS].get(str(execution.number), []) if entry["from"] == "call"]
    made = [one for one in world.executions(execution.number) if isinstance(one.cause, Call) and one.cause.number == execution.number]
    for entry in wake.calls:
        path = entry["path"]
        if "result" in entry:
            while made and made[0].program != entry["program"]:
                made.pop(0)
            path = made.pop(0).path if made else path
        wake.made.append({name: value for name, value in entry.items() if name != "from"} | {"path": path})
    return wake
