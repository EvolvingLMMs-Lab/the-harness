"""What is done with the executions of the Agent that go on: the walk of each tick, each wake, and calls that are made in order.

A tick and a wake are executions that go on (`UnfinishedExecution`), each step of them a change of the world of its own. A step that fails
leaves the others as they are. What only concerns the Agent itself is done in one step as far as it follows on itself (`_walk`): to measure, to trigger the nodes that do
nothing or only write to the context, and to record that. Each such step takes the time of a write to the disk, and there can be many ticks for one change of the world.
A program that a node calls, and a wake, begin when all before them has taken effect. Ticks are walked one after another, in the order of their events, in the thread that has the event occur; a
tick that an action of another causes waits until that one is over. So the blackboard is of one tick at a time. Each wake has a thread
of its own, and nothing waits for it but until it is known whether the model begins.

What one change of the world brings can be several things that come: all signals that arrive by one step to another location, or an external event with the
signals of what the App created with it. Each of these is handled as if it had come alone, or comes to the last node of the Selector. So they are for as many
ticks as that takes, one after another (`_share`): of each it is found, by the same tree, which leaf would handle it alone (`tick.handler`). Those that the same leaf handles are
for one tick, and so are those that none does. When a tick is over, what it was for and did not handle (`tick.handled_in`) is left with the rest, and that is
for the next one, which begins with this anew. Each handles something, so there is an end. A signal has arrived once it has: also if the Agent has gone on meanwhile there is a tick
for it. All signals on the blackboard are of one location, and are all that are received there (`blackboard.received`). For a tick that a signal is for that is where it arrived, so if the Agent
has gone on they are there as they were received then, which was kept (`initial`). For one that is only for an external event or for the clock it is where the Agent is now.
Before each of them it is found anew, by the tree as it is then, for which tick what is left is. But all of them are judged by the thresholds there were when the first of
them began, but for those of nodes that were rewritten since (`Tree.judged_as`): what came at the same time is judged by the same. Else the node that was triggered for some
of it, and is easier to hold by that, could take what it did not handle a moment before, and wake the model twice for one change.

CHOICES, REPLACEABLE: which of it is for one tick, which only `_share` says; and which signals are not one more thing that came, which only `_came`
says. These are on the blackboard all the same. What a call of a wake in progress brought about is there as an item of a kind of its own (`_as_own`). The rules of the walk and what is recorded do not depend on either.

In a tick for the clock nothing came, and it is for all that is there all the time. A node whose action wakes the model, and goes on with that since an earlier tick, is running then and does not begin again
(`tick.in_progress`). A Selector, a Sequence or a Parallel with a condition is triggered in it only if a leaf in it is, and in no tick while it is running since an earlier one: else nothing is begun by it, and it would be recorded each time.

A node that is triggered is recorded, and its thresholds change, before anything is done for it, in one step (`trigger`). When that is over,
one more step puts the result into the record (`conclude`); for a wake that is at its end, however it ends. If an execution that a leaf began goes on, that is in the tick in which the leaf returns what it came to, or is
stopped (`_keep_what_goes_on`, `tick.GOING_ON`); until then nothing is triggered and no threshold changes by it. A leaf that was stopped and is waited for again has its result put into the same record. If the model has begun,
however the wake ended (`wake.Ask`), a node grows and it is judged whether the model was due to be woken.

A wake can have to wait before its model begins, if as many execute already as whoever asks it lets (`Calling.waits`). It is a wake that goes on all the same:
the tick does not wait for it, and it is recorded at its end, also if the model never began.

After that the conditions are looked at that can be in order no longer (`_review`): those of the nodes whose thresholds changed, and those that
cover a new record. A tick does not begin to read the tree between a change of thresholds at the end of a wake and this: both are done
under one lock."""

from __future__ import annotations

import functools
import logging
import threading
from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from harness_agent.agent import behavior_tree, blackboard, context, fitting, growth, memory, nodes, situation
from harness_agent.agent.context import CONTEXTS, EXECUTED, OWN_TOOLS, QUEUED, TICKS
from harness_agent.agent.initial import ACCESSORIES, BROUGHT
from harness_agent.agent.nodes import AGENT, CONCLUDE, DETERMINE, IN_ORDER, MEASURE, SPLIT, TICK, TRIGGER, WAKE
from harness_agent.agent.records import CHANGED_NOTHING, Outcome, Records
from harness_agent.agent.tick import FAILURE, GOING_ON, RUNNING, SUCCESS, Node, Tick, Tree, Waited, awaited, begins, handled_in, handler, in_progress, read_tree, signals_asked_for, walk
from harness_agent.agent.wake import DONE, FAILED, INTERRUPTED, NOT_BEGUN, STOPPED, Ask, Wake, given
from harness_agent.app import SENT
from harness_agent.app.consent import ASK_NO_MORE, CANCELLED, WAITING
from harness_agent.app.exchange import is_participant
from harness_agent.app.participants import MADE_BY
from harness_agent.app.terminal import NOTE, OF_A_WAKE, PATH as TERMINAL
from harness_agent.world import Call, Event, Execution, Failed, ModelExecution, NoSuchObject, Refused, UnfinishedExecution, World, WorldError
from harness_agent.world.backends import NOT_GIVEN
from harness_agent.world.programs import shortened, sizes_for_bytes

if TYPE_CHECKING:
    from harness_agent.world.programs import Own

_LOG = logging.getLogger(__name__)


class AgentExecutions:
    """Given to `open_world` as `go_on`. `ask` has the model execute (`wake.Ask`). `on_end(wake)` is given each wake that ends, in its
    thread, when its context is gone. `worn` gives, for up to which version the Agent was brought, what it wore for which there were no objects then (`initial.beginning`).

    With a world that was open before, `resume` is called before `World.begin`. Before the world is closed, `close`."""

    def __init__(self, ask: Ask, *, on_end: Callable[[Wake], Any] | None = None, worn: Callable[[int], list[dict[str, Any]]] = lambda _brought: []) -> None:
        self._ask, self._on_end, self._worn = ask, on_end, worn
        self._lock = threading.Lock()
        self._changing = threading.RLock()  # held while thresholds change and conditions are determined anew at the end of a wake or a tick
        self._records: Records | None = None  # read when they are needed for the first time
        self._brought = False  # whether the Agent and the nodes are as they are now (`_bring`)
        self._reviewed: set[str] = set()  # the leaves that were looked at in this opening of the world
        self._judged_by: tuple[int, Tree] | None = None  # the tree for what came by one change, with the number of the first tick for that
        self._ahead: deque[UnfinishedExecution] = deque()  # ticks that are not walked yet
        self._walking = False
        self._beginning: Wake | None = None  # by the action that is being done
        self._left: frozenset[int] = frozenset()  # what was unfinished when the world was opened
        self._closed = False
        self._wakes: dict[Wake, threading.Thread] = {}
        self._scan = _WakeScan()

    def __call__(self, execution: UnfinishedExecution) -> None:
        """Take an execution that goes on."""
        if execution.record.path != AGENT or execution.record.program not in (TICK, WAKE, IN_ORDER):
            raise ValueError(f"{execution.record.program!r} of {execution.record.path!r} is no execution of the Agent that goes on")
        if execution.record.program == TICK:
            self._walk_in_turn(execution)
        elif execution.record.program == IN_ORDER:
            self._call_in_order(execution)
        elif self._beginning is None or self._beginning.execution is not None:
            self._interrupt(execution)
        else:
            self._begin(self._beginning, execution)

    def resume(self, world: World) -> None:
        """What was not over when the world was closed: a wake ends, and so does a tick whose walk had begun. Calls that were made in order fail, as it is not known what the last one came to. A tick that was still to be
        walked is."""
        left = world.unfinished()
        self._left = frozenset(one.number for one in left)
        own = [one for one in left if one.record.path == AGENT and one.record.program in (TICK, WAKE)]
        for execution in left:
            if execution.record.path == AGENT and execution.record.program == IN_ORDER and execution.handed_over:
                execution.end(failed="the world was closed before all of the calls were made")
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
            if isinstance(execution.record.cause, Call):  # for the rest of what a tick was for, which came before all that waits
                self._ahead.appendleft(execution)
            else:
                self._ahead.append(execution)
            if self._walking:
                return
            self._walking = True
        try:
            while True:
                clear_scan = False
                with self._lock:
                    if not self._ahead or self._closed:
                        self._walking = False
                        clear_scan = not self._wakes
                        execution = None
                    else:
                        execution = self._ahead.popleft()
                if execution is None:
                    if clear_scan:
                        self._scan.clear()
                    return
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
            tree = self._tree_for(execution)
            waited = awaited(execution.world, execution.content().get(GOING_ON, {}), tree)
            active_wakes = [wake for wake in self.wakes if wake.execution is not None]
            begun_calls = self._scan.calls_for([wake.execution for wake in active_wakes if wake.begun])
            wakes = {str(wake.execution.number): begun_calls.get(wake.execution.number, []) for wake in active_wakes}
            asked, kept = signals_asked_for(tree), self._kept(execution)
            came, begun = self._came(execution), {}
            done: dict[str, str] = {}  # what the leaves returned

            def trigger(me: Own, node: Node, inside: Callable[[], str] | None) -> str:
                if inside is not None:
                    if node.path not in begun:
                        if me.path(node.path) is None:  # it was removed since the tick began
                            return FAILURE
                        if node.path in waited or not came and not begins(node, tick.situation, functools.partial(self._in_progress, tick), waited):
                            return inside()
                        begun[node.path] = self._begin_trigger(tick, me, node)
                    result = inside()
                    me.call(AGENT, CONCLUDE, {"record": begun[node.path], "result": {"returned": result}})
                    return result
                if node.path not in done and node.path in waited:
                    done[node.path] = FAILURE if me.path(node.path) is None else waited[node.path].returns
                if node.path not in done:
                    if node.action["kind"] != nodes.NOTHING and not node.only_writes:
                        raise _Outward(node)
                    done[node.path] = self._triggered(tick, me, node)
                return done[node.path]

            def is_signal(one: dict[str, Any]) -> bool:
                """And not an external event, which can be done in a wake that goes on, too."""
                return one["what"] == situation.ARRIVED or one["what"] == situation.OWN and one["object"] in (kept.get("created") or ())

            def go(me: Own) -> Node | None:
                """The walk until a node is triggered whose action concerns others, which is given; None if it is over."""
                if tick.situation is None:
                    self._leave_what_is_of_no_node(tick, me, waited)
                    here, of_signals = me.location(), [one for one in came if is_signal(one)]
                    there = kept["received"] if of_signals and kept.get("at") not in (None, here) else None  # the Agent has gone on
                    now = blackboard.quantities(me, blackboard.received(me, asked, here)) if there is None or len(of_signals) < len(came) else None
                    then = now if there is None else blackboard.quantities(me, there)
                    now_for = self._share(tree, came, lambda one: then if is_signal(one) else now, waited) if len(came) > 1 else came
                    quantities = then if any(map(is_signal, now_for)) else now
                    # What came to this tick is not there as received besides, but where a condition asks for that.
                    arrived = {one["object"] for one in now_for if is_signal(one)} - set(asked)
                    quantities = [one for one in quantities if one["what"] != situation.RECEIVED or one["object"] not in arrived]
                    tick.situation = me.call(AGENT, MEASURE, {"came": now_for, "quantities": quantities, "wakes": wakes, "rest": [one for one in came if one not in now_for]})
                try:
                    tick.result = walk(tree.root, tick.situation, functools.partial(trigger, me), tick.returned, waited)
                except _Outward as outward:
                    return outward.node
                handled = handled_in(tree, tick.situation, tick.returned)
                tick.rest = self._go_on_with(execution, me, [one for one in came if one not in handled])
                me.change(context.drop(me.content(), tick.number))  # the wakes have what was written for them
                self._keep_what_goes_on(tick, me, waited, begun)
                return None

            # After an action that concerns others the walk is gone through again as far as it came, with what was returned.
            while (node := execution.in_one_step(go)) is not None:
                done[node.path] = self._triggered(tick, execution, node)
            with self._changing:
                self._review(execution, {told["node"] for told in tick.triggered}, [*tick.records, *(path for path in tick.concluded if path not in tick.records)])
            execution.end(tick.told())
        finally:
            tick.over.set()

    @staticmethod
    def _share(tree: Tree, came: list[dict[str, Any]], quantities: Callable[[dict[str, Any]], list[dict[str, Any]]], waited: Waited) -> list[dict[str, Any]]:
        """What of all that came the next tick is for: the first, and all else that the same leaf handles, or if none handles the first all that none does.
        `quantities` gives for each what there is besides."""
        by = [handler(tree, situation.alone({"items": quantities(one)}, one), waited) for one in came]
        return [one for one, node in zip(came, by) if node == by[0]]

    def _leave_what_is_of_no_node(self, tick: Tick, me: Own, waited: Waited) -> None:
        """When a tick begins: what is running of a node that is gone, or has another action now, is stopped and kept no more. Neither is what was stopped before and has ended."""
        own = me.content()
        going_on = own.get(GOING_ON, {})
        if len(waited) == len(going_on):
            return
        for path, one in going_on.items():
            if path not in waited and not one.get("stopped"):
                self._conclude_what_went_on(tick, me, one, {"returned": RUNNING, "ended": STOPPED, "reason": None})
        me.change(own | {GOING_ON: {path: one for path, one in going_on.items() if path in waited}})

    def _keep_what_goes_on(self, tick: Tick, me: Own, waited: Waited, begun: Mapping[str, str]) -> None:
        """When a tick is over: what a node is running with is kept if it returned that. What has ended has its result in the record of the trigger and is kept no more. A leaf that is running and
        did not return it is stopped, and that is its result until it is waited for again. `begun` has the records of the nodes that contain others and were triggered."""
        own = me.content()
        before = own.get(GOING_ON, {})
        going_on = before | {path: {"record": record, "action": None} for path, record in begun.items() if tick.returned.get(path) == RUNNING}
        kept = {}
        for path, one in going_on.items():
            returned, known = tick.returned.get(path), waited.get(path)
            is_leaf = one["action"] is not None
            if returned == RUNNING:
                kept[path] = one | ({"stopped": False} if is_leaf else {})
            elif is_leaf and known is not None and known.returns != RUNNING:
                self._conclude_what_went_on(tick, me, one, {"returned": known.returns} | ({} if known.failed is None else {"reason": known.failed}))
            elif not is_leaf and returned is not None:
                self._conclude_what_went_on(tick, me, one, {"returned": returned})
            else:
                if not one.get("stopped"):
                    self._conclude_what_went_on(tick, me, one, {"returned": RUNNING, "ended": STOPPED, "reason": None})
                if is_leaf:
                    kept[path] = one | {"stopped": True}
        if kept != before:
            me.change(own | {GOING_ON: kept})

    def _conclude_what_went_on(self, tick: Tick, me: Own, one: dict[str, Any], result: dict[str, Any]) -> None:
        """Put the result of what a node was running with into the record of its trigger. Of a leaf that is also the call, and all that changed by it until now."""
        if one["action"] is not None:
            world = tick.execution.world
            [begun] = world.executions(one["execution"] - 1, limit=1)
            made, changed_by = _done_by(world, begun)
            result = {"calls": shortened(made), "failed": sum("failed" in call for call in made), "changed_by": changed_by} | result
        me.call(AGENT, CONCLUDE, {"record": one["record"], "result": result})
        tick.concluded.append(one["record"])

    @staticmethod
    def _kept(execution: UnfinishedExecution) -> dict[str, Any]:
        return execution.content().get(TICKS, {}).get(str(execution.number), {})

    def _came(self, execution: UnfinishedExecution) -> list[dict[str, Any]]:
        """What came, without these signals, which are no other thing that came:
        - of the object that the external event names already with which they came;
        - of one that contains that and was created by the same change, as the conversation is with a new participant;
        - of an object that the one which contains it names by a path in its own content, as a message does what it is about, if that one came too or is
          named by the event (`_goes_with`)."""
        came = [one for one in execution.value if situation.arrives(one["what"])]  # from an earlier version there can be a clock event among them
        event = next((one for one in came if one["what"].startswith(situation.EXTERNAL)), None)
        if isinstance(execution.record.cause, Call):  # that was done for all that came by the change
            return came
        if len(came) == 1:
            return self._as_own(execution, came)
        named = set()
        if event is not None and event["object"] is not None:
            named.add(event["object"])
            for one in execution.world.executions(before=execution.number, latest_first=True):
                named |= {change.path for change in one.changed if change.how == "created" and f"{event['object']}/".startswith(f"{change.path}/")}
                if isinstance(one.cause, Event) and f"{one.path}/" == memory.APP:  # the first of that change
                    break
        arrived = {one["object"] for one in came if one["what"] == situation.ARRIVED}
        left_out = named | self._goes_with(execution, arrived, arrived | named)
        return self._as_own(execution, [one for one in came if one["what"] != situation.ARRIVED or one["object"] not in left_out])

    def _as_own(self, execution: UnfinishedExecution, came: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """What came, with an item of the kind `situation.OWN` for each that the Agent itself brought about:
        - the signal of an object that a call of a wake in progress created, if it arrives because of that;
        - the event which says that what the Agent sent out was done, and gives nothing besides. That is what `SENT` says, of whichever component (`harness_agent.app.exchange`),
          whether or not the wake that sent it still goes on.
        What failed, and what has a result, has another kind of event: that the model does not know yet.

        A file in the work directory that no execution created while a wake goes on was written by a tool of the model itself, or by a command: only the Agent changes what is there."""
        kept = self._kept(execution)
        during, created = set(kept.get("during", ())), set(kept.get("created", ()))
        sent = next((one for one in came if one["what"].startswith(situation.EXTERNAL) and one["what"].endswith(f"/{SENT}")), None)
        own_sent = sent is not None and self._is_own_sent(execution, sent)
        if not (during and created):
            return [situation.item(situation.OWN, one["value"], one["object"], one.get("id")) if one is sent and own_sent else one for one in came]
        return self._scan.as_own(execution, came, during, created, sent, own_sent=own_sent)

    def _is_own_sent(self, execution: UnfinishedExecution, sent: dict[str, Any]) -> bool:
        """Whether a `SENT` event settles something that the Agent itself had sent out."""
        world, agent = execution.world, execution.object
        target = sent["object"]
        if target is not None:
            _, content = _content_at(world, target)
            for name in MADE_BY:
                if isinstance(who := content.get(name), dict):
                    if who == {"object": AGENT}:
                        return True
                    if is_participant(who) or not isinstance(who.get("object"), str):
                        return False
                    return self._created_by_agent(world, agent, target, execution.number)
        event_start, about = self._sent_event(world, execution.number)
        target = target or about
        if target is None:
            return False
        try:
            obj = world.resolve(target)
        except NoSuchObject:
            obj = None
        if obj is not None:
            for one in world._records(0, before=event_start, object=obj, program=None, since=None, caller=NOT_GIVEN,
                                      limit=16, latest_first=True, failed=False):
                if one.changed and not (isinstance(one.cause, Call) and one.cause.program == "receive"):
                    return one.object == agent or _by_agent(world, agent, one.cause)
            return False
        component = sent["what"].removeprefix(situation.EXTERNAL).rpartition("/")[0]
        try:
            comp = world.resolve(f"{memory.APP}{component}")
        except NoSuchObject:
            return False
        for one in world._records(0, before=event_start, object=None, program=None, since=None, caller=comp,
                                  limit=16, latest_first=True, failed=False):
            if one.changed and one.path == target and not (isinstance(one.cause, Call) and one.cause.program == "receive"):
                return _by_agent(world, agent, one.cause)
        return False

    @staticmethod
    def _sent_event(world: World, before: int) -> tuple[int, str | None]:
        """The number of the execution at which the `SENT` event entered `/App`, and the path of the object the event named."""
        try:
            app = world.resolve(memory.APP.rstrip("/"))
        except NoSuchObject:
            return before, None
        for one in world._records(0, before=before, object=app, program="receive", since=None, caller=None,
                                  limit=8, latest_first=True, failed=False):
            if isinstance(one.cause, Event) and (value := one.arguments.get("value") or {}).get("kind") == SENT:
                return one.number, value.get("object")
        return before, None

    @staticmethod
    def _created_by_agent(world: World, agent: Any, target: str, before: int) -> bool:
        try:
            container = world.resolve(situation.container(target))
        except NoSuchObject:
            return False
        for one in world.executions(before=before, object=container, latest_first=True, failed=False, limit=32):
            if any(change.how == "created" and change.path == target for change in one.changed):
                return one.object == agent or _by_agent(world, agent, one.cause)
        return False

    @staticmethod
    def _goes_with(execution: UnfinishedExecution, arrived: set[str], there: set[str]) -> set[str]:
        """Which of the objects that `arrived` the one that contains them has a path to in its own content, or to what they are a link to, if that one is `there`
        and the Agent is not at it. All that such an object is, is said with the one that contains it. Where the Agent is at that one it is an adjacent
        object, and comes by itself."""
        world, here, inside = execution.world, execution.location(), {}
        for path in arrived:
            inside.setdefault(situation.container(path), []).append(path)
        found = set()
        with world.reading():
            for container in (inside.keys() & there) - {here}:
                leads_to = _paths_in(world, _content_at(world, container)[1])
                for path in inside[container] if leads_to else ():
                    id, content = _content_at(world, path)
                    if id in leads_to or isinstance(link := content.get("link"), str) and link in leads_to:
                        found.add(path)
        return found

    def _go_on_with(self, execution: UnfinishedExecution, me: UnfinishedExecution | Own, rest: list[dict[str, Any]]) -> int | None:
        """Another tick follows for the rest of what came, wherever the Agent is by now. Gives its number, None if there is nothing."""
        if not (rest := [one for one in rest if situation.arrives(one["what"])]):
            return None
        event = me.content()[TICKS][str(execution.number)].get("event")
        return me.call(AGENT, TICK, {"events": [situation.as_event(one, event) for one in rest]})

    def _tree_for(self, execution: UnfinishedExecution) -> Tree:
        """The tree by which a tick is judged: as it is now, but if the tick is for the rest of what came by one change with the thresholds there were for the first."""
        since = self._kept(execution).get("since") or execution.number
        with self._changing:
            self._bring(execution)
            tree = self._tree(execution)
        if self._judged_by is not None and self._judged_by[0] == since:
            tree = tree.judged_as(self._judged_by[1])
        self._judged_by = since, tree
        return tree

    @staticmethod
    def _tree(execution: UnfinishedExecution) -> Tree:
        return read_tree(execution.world, execution.world.resolve(behavior_tree.NAME, execution.object))

    def _bring(self, execution: UnfinishedExecution) -> None:
        """In a world that began with an earlier version, have the Agent and its nodes be as they are now. That is done once for a world (`initial.BROUGHT`), and whatever is missing
        later was changed or removed by somebody:
        - the Agent gets the programs that nodes call now, and the tree and the nodes get those that they have now;
        - what the first node wrote of the record there was at the beginning, a node of its own writes;
        - the first node writes all else that it writes now. One that the model added stays as it is;
        - no condition says of an item that it has to be the only one that caused the tick;
        - a node that the tree began with, when what judges whatever came began with a threshold that not all of it reached, has that begin anew, once;
        - the Selector in which nodes grow has the node that does nothing for what a wake in progress brought about (`behavior_tree.of_own_doings`), before all others;
        - the Agent gets the programs for what it wears and the one by which it says who may call them, and creates what it had of that outside of the world;
        - the Agent waits for one time of the clock after another at the interval there is now (`initial.CLOCK_INTERVAL`);
        - the nodes that grew say of what was about no object that it is about none, and not whatever it is about (`growth.about_none`);
        - the nodes that grew and wake the model, or cover whatever is in an object, are taken out (`growth.outgrown`), and the Agent gets the program that calls others in order."""
        if self._brought:
            return
        brought = execution.content().get(BROUGHT, 0)
        if brought < 1:
            self._bring_to_the_first(execution)
        if brought < 2:
            execution.call(AGENT, DETERMINE, {BROUGHT: 2, "under": self._tree(execution).selector.path})
        if brought < 4:  # one of version 3 has its accessories
            execution.call(AGENT, DETERMINE, {BROUGHT: 4, ACCESSORIES: self._worn(brought)})
        if brought < 6:  # one of version 5 waits so, at another interval
            execution.call(AGENT, DETERMINE, {BROUGHT: 6})
        if brought < 9:  # one of version 8 has only nodes that grew for one object, but some of them wake the model
            tree, grown = self._tree(execution), self._grown(execution)
            for node in tree.each():
                if node.path in grown and node.rewritten is None and (condition := growth.about_none(node.condition)) is not None:
                    execution.call(AGENT, DETERMINE, {"node": node.path, "condition": condition})
            execution.call(AGENT, DETERMINE, {BROUGHT: 9, "taken": growth.outgrown(self._tree(execution), grown)})
        self._brought = True

    def _bring_to_the_first(self, execution: UnfinishedExecution) -> None:
        """All that `_bring` does but for the last four, each of which is a version of its own."""
        tree = self._tree(execution)
        record = next((call["arguments"]["record"] for call in tree.last.action["before"] if call["program"] == "write_record"), None) if tree.root is tree.selector else None
        execution.call(AGENT, DETERMINE, {"record": record, "nodes": [node.path for node in tree.each() if node.path != f"{AGENT}/{behavior_tree.NAME}"]})
        if (before := behavior_tree.before_as_now(tree.last.action["before"])) is not None:
            execution.call(AGENT, DETERMINE, {"node": tree.last.path, "before": before})
        for node in tree.each():
            if (condition := behavior_tree.condition_as_now(node.condition)) is not None:
                execution.call(AGENT, DETERMINE, {"node": node.path, "condition": condition})
        anew = {node.path: condition for node in tree.each() if node.kind == nodes.LEAF and (condition := behavior_tree.begun_anew(
            node.condition, lambda place, path=node.path: execution.world.drawn(f"{path} anew {place}"))) is not None}
        for path in self._begun_harder(execution, tree.selector.path, set(anew)) if anew else ():
            execution.call(AGENT, DETERMINE, {"node": path, "condition": anew[path]})

    @staticmethod
    def _begun_harder(execution: UnfinishedExecution, first: str, among: set[str]) -> set[str]:
        """Which of these paths are of nodes that the tree began with, in the Selector at this path, of which a judgment of whatever came did not hold for all of it from
        the beginning, and whose condition nobody determined since. If it was all right at first, or was determined, what it is now is what somebody made it."""
        world = execution.world
        planted = {one.number for one in world.executions(object=world.resolve(behavior_tree.NAME, execution.object), program="plant")}
        begun = {f"{first}/{one.result}": one.arguments["content"]["condition"] for one in world.executions(object=world.resolve(first), program="insert")
                 if f"{first}/{one.result}" in among and isinstance(one.cause, Call) and one.cause.number in planted}
        return {path for path, condition in begun.items() if behavior_tree.begun_anew(condition, lambda _place: 0.0) is not None and not any(
            "condition" in one.arguments for one in world.executions(object=world.resolve(path), program=DETERMINE))}

    @staticmethod
    def _grown(execution: UnfinishedExecution) -> set[str]:
        """The paths of all nodes that grew, with those in them, and of the parts that these were split into."""
        world = execution.world
        added: dict[int, list[str]] = {}  # by the execution of `grow` that added them
        for one in world.executions(program="insert"):
            if isinstance(one.cause, Call):
                added.setdefault(one.cause.number, []).append(f"{one.path}/{one.result}")
        steps = [*world.executions(object=world.resolve(behavior_tree.NAME, execution.object), program="grow"), *world.executions(program=SPLIT)]
        paths: set[str] = set()
        for one in sorted(steps, key=lambda one: one.number):  # a part can be split again
            if one.program == "grow" and (isinstance(one.cause, Call) and one.cause.program == CONCLUDE or one.arguments.get("under") in (None, *paths)):
                paths.update(added.get(one.number, ()))
            elif one.program == SPLIT and one.path in paths:  # by an earlier version, in which the parts were created so
                paths |= {change.path for change in one.changed if change.how == "created"}
        return paths

    @staticmethod
    def _was_walked(execution: UnfinishedExecution) -> bool:
        return any(isinstance(one.cause, Call) and one.cause.number == execution.number
                   for one in execution.world.executions(execution.number, object=execution.object, program=MEASURE))

    @staticmethod
    def _begin_trigger(tick: Tick, me: UnfinishedExecution | Own, node: Node) -> str:
        """A node is triggered: it is recorded, and its thresholds change. Gives the path of the record."""
        record = me.call(AGENT, TRIGGER, {"node": node.path})["record"]
        tick.records.append(record)
        return record

    def _triggered(self, tick: Tick, me: UnfinishedExecution | Own, node: Node) -> str:
        """Carry out a leaf whose condition holds and that is not waited for. While the wake that it began goes on (`tick.in_progress`) the node is running; its action does not begin, and it is not
        triggered, and neither is one that was removed since the tick began. `me` is the Agent as the execution of the tick, or in a step of that."""
        if me.path(node.path) is None:
            return FAILURE
        if self._in_progress(tick, node):
            return RUNNING
        told: dict[str, Any] = {"node": node.path, "result": RUNNING}
        tick.triggered.append(told)
        record, result = None, {"calls": [], "failed": 0, "changed_by": []}
        try:
            if node.action["kind"] == nodes.WAKE_MODEL:
                record = self._wake(tick, node, told, result)
            else:
                record = self._begin_trigger(tick, me, node)
                told |= self._act(tick, me, node, result)
        except WorldError as err:
            told |= {"result": FAILURE, "reason": str(err)}
            result["reason"] = str(err)
        if told["result"] == RUNNING:  # it has the rest done when that is over
            begun = {"record": record, "action": node.action, "execution": told["execution"], "stopped": False}
            me.revise(lambda content: content | {GOING_ON: content.get(GOING_ON, {}) | {node.path: begun}})
        elif record is not None and "wake" not in told:  # and so has a wake that goes on
            me.call(AGENT, CONCLUDE, {"record": record, "result": result | {"returned": told["result"]}})
        return told["result"]

    def _act(self, tick: Tick, me: UnfinishedExecution | Own, node: Node, result: dict[str, Any]) -> dict[str, Any]:
        """Do the action of a leaf that does not wake the model. Gives the `result` that the leaf returns, and the number of the `execution` if that goes on. The `result` that is given is what is recorded
        of it, and stays as far as it got if the action fails."""
        action = node.action
        if action["kind"] == nodes.NOTHING:
            return {"result": SUCCESS}
        action = {name: action[name] for name in ("path", "program", "arguments")}
        made = action | {"path": _whole_path(me, action["path"])}
        last = None if node.only_writes else next(tick.execution.world.executions(latest_first=True, limit=1)).number
        try:
            self._call_once(me, action | {"arguments": given(action["arguments"])})
        except WorldError as err:
            result |= {"calls": shortened([made | {"failed": str(err)}]), "failed": 1}
            raise
        if last is None:
            result |= {"calls": shortened([made]), "changed_by": [{"path": made["path"], "program": made["program"], "changed": [AGENT]}]}
            return {"result": SUCCESS}
        world = tick.execution.world
        begun = next(one for one in world.executions(last) if isinstance(one.cause, Call) and one.cause.number == tick.number)
        if begun.ended is None:
            return {"result": RUNNING, "execution": begun.number}
        calls, changed_by = _done_by(world, begun)
        result |= {"calls": shortened(calls), "failed": sum("failed" in call for call in calls), "changed_by": changed_by}
        if begun.failed_later is not None:
            raise Failed(begun.failed_later)
        return {"result": SUCCESS}

    @staticmethod
    def _in_progress(tick: Tick, node: Node) -> bool:
        return in_progress(tick.execution.world, tick.execution.object, node, nothing_came=not situation.came(tick.situation))

    @staticmethod
    def _call_once(me: UnfinishedExecution | Own, call: Mapping[str, Any]) -> None:
        if call["program"] in nodes.STEPS and me.id(call["path"]) == me.id():
            raise Refused(f"{call['program']!r} of the Agent is no action")
        me.call(call["path"], call["program"], call["arguments"])

    def _call_in_order(self, execution: UnfinishedExecution) -> None:
        """Make the calls of `IN_ORDER`, each when the one before is over. This returns when all are made or one failed, so that whoever called knows what came of it at once, or when one of them goes on; then the rest is done without waiting for it here."""
        waits = threading.Event()

        def make() -> None:
            failed = None
            try:
                for one in execution.value:
                    try:
                        if one["program"] in OF_A_WAKE and _is_terminal(execution, one["path"]) or one["program"] in nodes.STEPS and execution.id(one["path"]) == execution.object.id:
                            raise Refused(f"{one['program']!r} of {one['path']!r} is not called so")
                        execution.call_to_its_end(one["path"], one["program"], given(one["arguments"]), stopped=lambda: waits.set() or self._closed)
                    except WorldError as err:
                        failed = str(err)
                        break
                if not self._closed:  # else that is done when the world is opened again
                    execution.end(failed=failed)
            except Exception:
                if not self._closed:
                    _LOG.exception("the calls of execution %d were not brought to their end", execution.number)
            finally:
                waits.set()

        threading.Thread(target=make, name=f"calls {execution.number}", daemon=True).start()
        waits.wait()

    def _wake(self, tick: Tick, node: Node, told: dict[str, Any], result: dict[str, Any]) -> str:
        """A node that wakes the model is triggered, and begins a wake, whose number is in what is `told` once the model has begun. Gives the path of the record."""
        # Not in the same step: what the memory puts away for a new record is found only when that has taken effect.
        trigger = tick.execution.call(AGENT, TRIGGER, {"node": node.path})
        record = trigger["record"]
        tick.records.append(record)

        def prepare(me: Own) -> WorldError | None:
            try:
                for call in node.action["before"]:
                    self._call_once(me, call)
            except WorldError as err:
                return err
            me.call(AGENT, CONCLUDE, {"record": record})  # before the model begins: it is there however the wake ends
            return None

        try:
            failed = tick.execution.in_one_step(prepare)
        except WorldError as err:
            failed = err
        if failed is None:
            wake = self._beginning = Wake(tick, node.path, record, trigger["condition"] or node.condition)  # it can contain others now
            try:
                tick.execution.call(AGENT, WAKE, {"node": node.path, "record": wake.record, "condition": wake.condition})
                if not wake.begun and not wake.queued:
                    result |= {"ended": NOT_BEGUN, "executed": False}
                    failed = Refused(wake.reason or "the model did not begin")
            except WorldError as err:
                failed = err
            finally:
                self._beginning = None
        if failed is not None:
            told |= {"result": FAILURE, "reason": str(failed)}
            result["reason"] = str(failed)
        else:
            told |= {"result": SUCCESS, "wake": wake.execution.number}
        return record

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
            if wake.begun or wake.queued:
                wake.tick.over.wait()  # then it is known which nodes were triggered
                self._conclude(wake)
            else:
                wake.execution.revise(lambda content: context.drop(content, wake.execution.number))
            try:
                wake.execution.end(wake.told())
            except WorldError:  # the calls are more than one value can hold; the records of what they called stay
                wake.execution.end(wake.told() | {"calls": []})
            if (wake.begun or wake.queued) and self._on_end is not None:
                self._on_end(wake)
        except Exception:
            if not self._closed:
                _LOG.exception("wake %d was not brought to its end", wake.execution.number)
        finally:
            with self._lock:
                del self._wakes[wake]
                idle = not self._wakes and not self._ahead and not self._walking
            if idle:
                self._scan.clear()
            known.set()

    def _conclude(self, wake: Wake) -> None:
        """What is done when a wake has ended, as one change (`conclude` of the Agent). Whether a node grows is found by reading the tree, so if
        that has changed until the step is made it is found again. Then the conditions are looked at."""
        world = wake.execution.world
        _ask_no_more(wake.execution)
        # The steps of the Agent itself are not brought about by the model.
        calls = [one for one in (self._wake_calls(wake) if wake in self.wakes else self._calls(wake.execution)) if not (one["path"] == AGENT and one["program"] in nodes.STEPS)]
        by = _changed_by(calls) + wake.changed_by
        wake.changed = list(dict.fromkeys(path for one in by for how in memory.CHANGES for path in one.get(how, ())))
        given = {"record": wake.record, "node": wake.node, "condition": wake.condition, "changed": bool(wake.changed), "settled": wake.executed,
                 "result": {"calls": shortened(wake.made), "failed": sum("failed" in one for one in wake.made), "changed_by": by,
                            "ended": wake.ended, "reason": wake.reason, "executed": wake.executed, "said": wake.said}}
        with self._changing:
            done = None
            while done is None:
                tree = self._tree(wake.execution)
                grown = growth.grown(world, wake, tree, self._recorded(wake.execution), lambda: self._grown(wake.execution), _to_repeat(wake, calls)) if wake.executed else None
                done = wake.execution.call(AGENT, CONCLUDE, given | {"grown": grown, behavior_tree.REWRITES: tree.rewrites})
            wake.grown, wake.due = done["grown"], done["due"]
            self._review(wake.execution, {wake.node}, [wake.record])

    def _review(self, execution: UnfinishedExecution, changed: set[str], records: list[str]) -> None:
        """Have the condition of each node determined anew that does not hold for the records any more (`growth.determined`). Looked at are the nodes
        whose thresholds have `changed`, those that cover one of the new `records`, and those that were not looked at yet."""
        world, recorded = execution.world, self._recorded(execution)
        names = [path.rpartition("/")[2] for path in records]
        points = [point.situation() for point in [recorded.add(name) for name in names] if point is not None]
        tree = self._tree(execution)
        ahead = deque(unit.path for unit in growth.units(tree) if unit.path not in self._reviewed or unit.path in changed or any(map(unit.holds, points)))
        while ahead:
            path = ahead.popleft()
            self._reviewed.add(path)
            while True:
                unit = next((unit for unit in growth.units(tree) if unit.path == path), None)
                if unit is None:  # it was removed since
                    break
                found = growth.determined(world, tree, unit, recorded, self._own_outcome(execution, unit.node))
                if found is None:
                    break
                as_read = {behavior_tree.REWRITES: tree.rewrites}  # if it was rewritten since nothing is done, and it is looked at again
                if isinstance(found, growth.Parts):
                    parts = execution.call(AGENT, SPLIT, as_read | {"node": path, "nodes": found.nodes})
                else:
                    parts = execution.call(AGENT, DETERMINE, as_read | {"node": found.node, "condition": found.condition}) and None
                tree = self._tree(execution)
                if parts:
                    ahead += parts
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
        return frozenset((_whole_path(execution, one.get("path")), one.get("program")) for one in nodes.calls_of(node.action)) if done is None else done

    def _ask_and_call(self, wake: Wake, known: threading.Event) -> tuple[str, str | None]:
        """Give the model the context and make the calls it asks for, again and again. Gives how it ended, and why."""
        begun: list[ModelExecution] = []

        def on_begin(execution: ModelExecution) -> None:
            stop = wake.to_stop()
            call.begins()
            wake.model_execution, wake.begun = execution, True
            begun.append(execution)
            known.set()
            if stop or wake.stopping:  # it was to stop just before this one began
                wake.stopping = stop or wake.stopping
                wake.execution.world.model.stop(execution)

        def over(ended: str) -> str:
            return ended if wake.executed else NOT_BEGUN

        call = Calling(self, wake, known)
        try:
            while True:
                begun.clear()
                if why := wake.to_stop():
                    return over(STOPPED), why
                try:
                    entries = wake.execution.content()[CONTEXTS][str(wake.execution.number)]
                    reply = self._ask(fitting.Given(entries, functools.partial(self._fitted, wake)), on_begin=on_begin, call=call)
                except BaseException as err:  # an execution that is stopped raises what is no `Exception`
                    if why := wake.to_stop():
                        return over(STOPPED), why
                    return over(FAILED), f"{type(err).__name__}: {err}"
                if begun:
                    self._executes(wake)
                    wake.said = wake.said or bool(reply.text.strip()) or reply.other
                if self._closed:
                    return INTERRUPTED, None
                if not begun:
                    return over(FAILED), "the execution of the model did not begin at the model of the world"
                if not reply.calls and not wake.to_stop():
                    return DONE, None
                for asked in reply.calls:
                    if wake.to_stop():
                        break
                    call(asked)
        finally:
            with wake.calling:  # one that is being made is brought to its end
                wake.over = True

    def _to_give_up(self, wake: Wake) -> Any:
        return self._closed or wake.to_stop()

    def _fitted(self, wake: Wake, takes: fitting.Takes, results: fitting.Takes | None = None) -> list[dict[str, Any]]:
        """Have each content in the context of a wake be one that the model takes, and give the context. What its calls return is fitted when it is written there."""
        number = str(wake.execution.number)
        entries = wake.execution.content()[CONTEXTS][number]
        wake.takes = results or fitting.Takes(takes.block, None, takes.file)
        takes, read = fitting.room_for_contents(takes, [context.blocks_of(entry) for entry in entries]), {}
        fitted = []
        for entry in entries:
            if "content" in entry:
                content, found = fitting.fit(entry["content"], takes, str(entry.get("path") or ""), context.LONGEST, lambda: self._to_give_up(wake))
                entry, read = entry | {"content": content}, read | found
            fitted.append(entry)
        if fitted != entries:
            wake.execution.revise(lambda content: content | {CONTEXTS: content[CONTEXTS] | {number: fitted}})
        if read:
            wake.execution.call(AGENT, CONCLUDE, {"record": wake.record, "read": read})
        return fitted

    @staticmethod
    def _executes(wake: Wake, open_to_refusal: bool = False) -> None:
        """The model has begun. That is kept in the world, for when it is closed before the end of the wake. With `open_to_refusal` it is not certain yet, and can be taken back
        (`_refused`), unless it was so before."""
        wake.open_to_refusal = open_to_refusal and not wake.executed
        if wake.begun and not wake.executed:
            wake.execution.revise(lambda content: context.executed(content, wake.execution.number, True))
            wake.executed = True

    @staticmethod
    def _refused(wake: Wake) -> None:
        """The model did not begin with what was sent last."""
        if wake.open_to_refusal and wake.executed:
            wake.execution.revise(lambda content: context.executed(content, wake.execution.number, False))
            wake.executed = wake.open_to_refusal = False

    def _make(self, wake: Wake, call: Any) -> dict[str, Any]:
        """Make one call the model asks for and write it, with what came of it, to the context. Gives what was written."""
        call = call if isinstance(call, Mapping) else {}
        asked = {name: call.get(name) for name in ("path", "program")} | {"arguments": call.get("arguments") or {}}
        with wake.calling:
            if not wake.over and not self._closed:
                self._executes(wake)
            why = ("the model did not begin" if not wake.begun else "the wake is over" if wake.over or self._closed
                   else f"the wake is to stop: {wake.to_stop()}" if wake.to_stop() else "")
            if why:
                return context.of_call(asked, failed=f"nothing was called, {why}")
            path = _whole_path(wake.execution, asked["path"])  # before the call: it can move the Agent
            entry = context.of_call(asked, failed=str(call["failed"])) if "failed" in call else self._call_for_model(wake, asked)
            number = wake.execution.number
            if "content" in entry and wake.takes is not None:
                room = fitting.room_for_contents(wake.takes, [context.blocks_of(entry)])
                entry |= {"content": fitting.fit(entry["content"], room, path or "", context.LONGEST, lambda: self._to_give_up(wake))[0]}
            try:
                wake.execution.revise(lambda content: context.add(content, number, entry))
            except WorldError as err:  # it is more than a content can hold
                entry = context.of_call({name: asked[name] for name in ("path", "program")} | {"arguments": {}}, failed=f"it was called, but: {err}")
                wake.execution.revise(lambda content: context.add(content, number, entry))
            wake.calls.append(entry)
            wake.made.append({name: value for name, value in context.for_record(entry).items() if name != "from"} | {"path": path})
            return entry

    def _call_for_model(self, wake: Wake, asked: dict[str, Any]) -> dict[str, Any]:
        """Call what the model asks for. If the execution of that goes on it is waited for, so that the model has what it comes to. Gives the entry of the context."""
        try:
            path = asked["path"]
            if asked["program"] in nodes.STEPS and wake.execution.id(path) == wake.execution.object.id:
                raise Refused(f"{asked['program']!r} of the Agent is called by no model")
            if asked["program"] in OF_A_WAKE and _is_terminal(wake.execution, path):
                raise Refused(f"{asked['program']!r} of {path!r} is called by no model")
            whole = _whole_path(wake.execution, path)  # before the call: it can remove the object
            result = wake.execution.call_to_its_end(path, asked["program"], given(asked["arguments"]), stopped=lambda: self._to_give_up(wake))
        except WorldError as err:
            return context.of_call(asked, failed=str(err))
        return context.of_result(asked, result, whole)

    def _wake_calls(self, wake: Wake) -> list[dict[str, Any]]:
        """The calls that an active `wake` has made until now, read incrementally across ticks."""
        assert wake.execution is not None
        return self._scan.calls_of(wake.execution)

    @staticmethod
    def _calls(execution: UnfinishedExecution, after: int | None = None) -> list[dict[str, Any]]:
        """The calls that a wake or a tick has made until now, as the world recorded them but with the sizes of bytes in their place, each with the paths of the objects that were `created`,
        `changed` or `removed` by it and by what it called. `after` is the number of an execution before the first of them, if it is not the one
        that makes them."""
        return _calls_by(execution.world, execution.number, execution.number if after is None else after)

    def _interrupt(self, execution: UnfinishedExecution) -> None:
        """End a tick or a wake that nobody goes on with. The records of what was triggered say so, and with a wake all is done that is done at
        the end of one."""
        told: dict[str, Any] = {}
        # Asked first: with the end of a wake that is gone from the content.
        ended = NOT_BEGUN if execution.record.program == WAKE and execution.number not in execution.content()[EXECUTED] else INTERRUPTED
        for record in _open_records(execution):
            if execution.record.program == WAKE:
                self._conclude(_left_wake(execution))
            else:
                execution.call(AGENT, CONCLUDE, {"record": record, "result": {"calls": [], "ended": INTERRUPTED, "reason": None}})
        if execution.record.program == WAKE:
            told = {"tick": execution.value["tick"], "node": execution.value["node"]}
        elif (rest := self._go_on_with(execution, execution, self._kept(execution).get("rest") or [])) is not None:
            told = {"rest": rest}
        execution.revise(lambda content: context.drop(content, execution.number))
        execution.end(told | {"ended": ended})


class Calling:
    """What an `Ask` is given as `call`: it makes a call that the model asks for (`AgentExecutions._make`), and has what else one needs whose model goes on by itself."""

    def __init__(self, executions: AgentExecutions, wake: Wake, known: threading.Event) -> None:
        self._executions, self._wake, self._known = executions, wake, known
        self.touched: Callable[[], Any] = lambda: None  # called when something was done in the world by one of these

    def __call__(self, asked: Any) -> dict[str, Any]:
        entry = self._executions._make(self._wake, asked)
        self.touched()
        return entry

    @property
    def world(self) -> World:
        """To read there."""
        return self._wake.execution.world

    def to_stop(self) -> str:
        """Why nothing is to follow any more, "" if something may."""
        wake = self._wake
        return wake.to_stop() or ("the wake is over" if wake.over or self._executions._closed else "")

    def waits(self) -> None:
        """The model does not begin yet: whoever asks it waits for the turn of this wake. The tick that began the wake goes on meanwhile."""
        wake = self._wake
        wake.execution.revise(lambda content: context.queued(content, wake.execution.number, True))
        wake.queued = True
        self._known.set()
        self.touched()

    def begins(self) -> None:
        wake = self._wake
        if wake.queued and not wake.begun:
            wake.execution.revise(lambda content: context.queued(content, wake.execution.number, False))

    def asked(self) -> None:
        """The context is sent out to the model now, which counts as begun from here on."""
        self._executions._executes(self._wake, open_to_refusal=True)

    def refused(self) -> None:
        """It is certain that the model did not begin with what was sent last."""
        self._executions._refused(self._wake)

    def answers(self) -> None:
        """Something came back from the model."""
        self._executions._executes(self._wake)

    def step(self, path: str, program: str, arguments: Mapping[str, Any]) -> Any:
        """Call a program for the wake and not for the model, such as one of `OF_A_WAKE`. It is because of something that the model put out."""
        if self._executions._closed:
            raise Refused("the world is closed")
        self._executions._executes(self._wake)
        result = self._wake.execution.call(path, program, arguments)
        self.touched()
        return result

    def did(self, entry: Mapping[str, Any], *, changed_by: Iterable[Mapping[str, Any]] = (), notes: Iterable[tuple[str, Mapping[str, Any]]] = ()) -> None:
        """What the model did by a tool of its own, with `own_tool`, which one, in the `entry`, and if it failed `failed`. It goes into the record of the wake, and not into
        the context. `changed_by` are the objects that changed by it, as in the record; each of the `notes` is written down by the object at a path, the Terminal or a
        workspace. All of it is one step, so what was said before the wake is cut short is there."""
        wake, execution = self._wake, self._wake.execution
        entry = shortened(dict(entry)) | ({"changed_by": list(changed_by)} if changed_by else {})

        def do(me: Own) -> None:
            for path, note in notes:
                me.call(path, NOTE, note)
            me.change(context.by_own_tool(me.content(), execution.number, entry))

        with wake.calling:
            if wake.over or self._executions._closed:
                return
            self._executions._executes(wake)
            execution.in_one_step(do)
            _made_by_own_tool(wake, entry)
        self.touched()


def _made_by_own_tool(wake: Wake, entry: dict[str, Any]) -> None:
    wake.made.append({name: value for name, value in entry.items() if name != "changed_by"})
    wake.changed_by += entry.get("changed_by", [])


def _ask_no_more(execution: UnfinishedExecution) -> None:
    """What the model asked in a wake that is over waits for an answer no more."""
    world = execution.world
    try:
        terminal = world.resolve(TERMINAL)
    except WorldError:  # there is none
        return
    for obj in (terminal, *(obj for _, obj in world.components(terminal))):
        if any(one.get("wake") == execution.number and one["state"] == WAITING for one in world.content(obj).get("requests", [])):
            execution.call(world.path(obj), ASK_NO_MORE, {"state": CANCELLED})


def _is_terminal(execution: UnfinishedExecution, path: str) -> bool:
    return f"{execution.path(path)}/".startswith(f"{TERMINAL}/")


def _calls_by(world: World, number: int, after: int, only: int | None = None) -> list[dict[str, Any]]:
    """The calls that the execution with a number made, as `AgentExecutions._calls` gives them; with `only`, the one that led to the execution with that number."""
    calls, found = {}, []  # of each execution, the call that led to it
    for one in world.executions(after):
        if not isinstance(one.cause, Call):
            continue
        if one.cause.number == number and only in (None, one.number):
            found.append({"path": one.path, "program": one.program, "arguments": sizes_for_bytes(one.arguments)})
            call = found[-1]
        elif (call := calls.get(one.cause.number)) is None:
            continue
        calls[one.number] = call
        for change in one.changed:
            if change.path not in (paths := call.setdefault(change.how, [])):
                paths.append(change.path)
    return found


@dataclass
class _TrackedWake:
    """Incremental call and touched-path index for one `WAKE` execution."""

    found: list[dict[str, Any]] = field(default_factory=list)
    call_of: dict[int, dict[str, Any]] = field(default_factory=dict)
    touched: dict[str, list[int]] = field(default_factory=dict)


class _WakeScan:
    """Incremental cursor over `world.executions` shared by `_walk`, `_as_own`, and `_conclude` while wakes are active."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._world: World | None = None
        self._from: int | None = None
        self._last: int = 0
        self._open: set[int] = set()
        self._wake_of: dict[int, int] = {}
        self._wakes: dict[int, _TrackedWake] = {}
        self._created: dict[str, list[tuple[int, int | None]]] = {}
        self._sent: list[tuple[int, str | None]] = []

    def clear(self) -> None:
        with self._lock:
            self._reset(None, None)

    def _reset(self, world: World | None, start_after: int | None) -> None:
        self._world = world
        self._from = start_after
        self._last = 0 if start_after is None else start_after
        self._open.clear()
        self._wake_of.clear()
        self._wakes.clear()
        self._created.clear()
        self._sent.clear()

    def _advance(self, execution: UnfinishedExecution, start_after: int) -> None:
        world, agent = execution.world, execution.object
        if world is not self._world or self._from is None or start_after < self._from:
            self._reset(world, start_after)
        with world.reading():
            for number in list(self._open):
                found = list(world.executions(number - 1, before=number + 1))
                if not found:
                    self._open.discard(number)
                    continue
                [one] = found
                self._record_changes(one)
                if one.ended is not None:
                    self._open.discard(number)
            for one in world.executions(self._last):
                self._last = one.number
                if one.program == WAKE and one.object == agent:
                    self._wake_of[one.number] = one.number
                    self._wakes.setdefault(one.number, _TrackedWake())
                elif isinstance(one.cause, Call) and (wake_num := self._wake_of.get(one.cause.number)) is not None:
                    self._wake_of[one.number] = wake_num
                    tracked = self._wakes[wake_num]
                    if one.cause.number == wake_num:
                        entry: dict[str, Any] = {"path": one.path, "program": one.program, "arguments": sizes_for_bytes(one.arguments)}
                        tracked.found.append(entry)
                        tracked.call_of[one.number] = entry
                    elif (parent_entry := tracked.call_of.get(one.cause.number)) is not None:
                        tracked.call_of[one.number] = parent_entry
                if f"{one.path}/" == memory.APP and isinstance(one.cause, Event) and (value := one.arguments.get("value") or {}).get("kind") == SENT:
                    self._sent.append((one.number, value["object"]))
                self._record_changes(one)
                if one.ended is None and (one.number in self._wake_of or not (one.object == agent and one.program == TICK)):
                    self._open.add(one.number)

    def _record_changes(self, one: Any) -> None:
        wake_num = self._wake_of.get(one.number)
        tracked = None if wake_num is None else self._wakes.get(wake_num)
        call = None if tracked is None else tracked.call_of.get(one.number)
        for change in one.changed:
            if call is not None and change.path not in (paths := call.setdefault(change.how, [])):
                paths.append(change.path)
            if tracked is not None:
                nums = tracked.touched.setdefault(change.path, [])
                idx = bisect_left(nums, one.number)
                if idx == len(nums) or nums[idx] != one.number:
                    nums.insert(idx, one.number)
            if change.how == "created":
                creations = self._created.setdefault(change.path, [])
                idx = bisect_left(creations, one.number, key=lambda item: item[0])
                if idx == len(creations) or creations[idx][0] != one.number:
                    creations.insert(idx, (one.number, wake_num))

    def _copied_calls(self, wake_number: int) -> list[dict[str, Any]]:
        tracked = self._wakes.get(wake_number)
        if tracked is None:
            return []
        return [{name: list(value) if name in memory.CHANGES else value for name, value in call.items()} for call in tracked.found]

    def calls_of(self, execution: UnfinishedExecution) -> list[dict[str, Any]]:
        with self._lock:
            self._advance(execution, execution.number - 1)
            return self._copied_calls(execution.number)

    def calls_for(self, executions: Iterable[UnfinishedExecution]) -> dict[int, list[dict[str, Any]]]:
        found = list(executions)
        if not found:
            return {}
        with self._lock:
            self._advance(found[0], min(one.number for one in found) - 1)
            return {one.number: self._copied_calls(one.number) for one in found}

    def as_own(self, execution: UnfinishedExecution, came: list[dict[str, Any]], during: set[int], created: set[str],
               sent: dict[str, Any] | None, *, own_sent: bool | None = None) -> list[dict[str, Any]]:
        world, before, first = execution.world, execution.number, min(during)
        with self._lock:
            self._advance(execution, first - 1)
            wakes = {number for number in during if first <= number < before and number in self._wakes}
            about = None
            if own_sent is None and sent is not None and self._sent:
                idx = bisect_left(self._sent, before, key=lambda item: item[0]) - 1
                if idx >= 0 and self._sent[idx][0] >= first:
                    about = self._sent[idx][1]

            def made_by_wakes(path: str | None) -> bool | None:
                if path is None:
                    return None
                last_by = -1
                for wake_num in wakes:
                    if nums := self._wakes[wake_num].touched.get(path):
                        pos = bisect_left(nums, before) - 1
                        if pos >= 0 and nums[pos] >= first and nums[pos] > last_by:
                            last_by = nums[pos]
                last_other_create = -1
                if creations := self._created.get(path):
                    pos = bisect_left(creations, before, key=lambda item: item[0]) - 1
                    while pos >= 0 and creations[pos][0] >= first:
                        if creations[pos][1] not in wakes:
                            last_other_create = creations[pos][0]
                            break
                        pos -= 1
                if last_by < 0 and last_other_create < 0:
                    return None
                return last_by > last_other_create

            has_wakes = bool(wakes)
            resolved_sent = (False if sent is None else bool(made_by_wakes(sent["object"] or about))) if own_sent is None else own_sent
            own_created = {path: found for path in created if (found := made_by_wakes(path)) is not None}

        def is_own(one: dict[str, Any]) -> bool:
            if one is sent:
                return resolved_sent
            return one["what"] == situation.ARRIVED and one["object"] in created and own_created.get(one["object"], has_wakes and _is_file(world, one["object"]))

        return [situation.item(situation.OWN, one["value"], one["object"], one.get("id")) if is_own(one) else one for one in came]


def _by_agent(world: World, agent: Any, cause: Any) -> bool:
    """Whether an execution was caused, directly or through other calls, by a call of the Agent."""
    seen: set[int] = set()
    while isinstance(cause, Call) and cause.number not in seen:
        if cause.object == agent:
            return True
        seen.add(cause.number)
        parent = next(world._records(cause.number - 1, before=cause.number + 1, object=None, program=None,
                                     since=None, caller=NOT_GIVEN, limit=1, latest_first=False, failed=None), None)
        cause = None if parent is None else parent.cause
    return False


def _changed_by(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Of some calls (`AgentExecutions._calls`) those by which objects changed, without their arguments."""
    return [{name: value for name, value in one.items() if name != "arguments"} for one in calls if set(memory.CHANGES) & set(one)]


def _done_by(world: World, begun: Execution) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """What the execution came to that the action of a node began, as it is recorded: the calls, and by which of them objects changed. In place of the call of `IN_ORDER` there are those that this made, so that what a node does by it
    has the same outcome as when the model did it."""
    in_order = (begun.path, begun.program) == (AGENT, IN_ORDER)
    calls = _calls_by(world, begun.number, begun.number) if in_order else _calls_by(world, begun.cause.number, begun.number - 1, only=begun.number)
    made = [{name: call[name] for name in ("path", "program", "arguments")} for call in calls]
    if begun.failed_later is not None:
        if in_order:
            own = [one for one in world.executions(begun.number) if isinstance(one.cause, Call) and one.cause.number == begun.number]
            asked = nodes.calls_of({"path": begun.path, "program": begun.program, "arguments": begun.arguments})
            if (not own or own[-1].failed_later is None) and len(made) < len(asked):  # the next one failed at once, and has no record
                made.append(sizes_for_bytes(asked[len(made)]))
        if made:
            made[-1]["failed"] = begun.failed_later
    return made, _changed_by(calls)


def _to_repeat(wake: Wake, calls: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The calls of a wake by which objects changed, in their order and as the model asked for them, but each by the path from the top level. None if something changed in another way: by a tool of the model itself, by what was
    called for the wake and not for the model, or by a call that failed in the end. `calls` are all that were made in it (`AgentExecutions._calls`)."""
    if wake.changed_by:
        return None
    paths = [one["path"] for one in wake.made if "own_tool" not in one]
    asked = [{"path": path, "program": entry["program"], "arguments": entry["arguments"]} for path, entry in zip(paths, wake.calls) if "failed" not in entry]
    place, found = 0, []
    for one in calls:
        at = next((at for at in range(place, len(asked)) if (asked[at]["path"], asked[at]["program"]) == (one["path"], one["program"])), None)
        place = place if at is None else at + 1
        if set(memory.CHANGES) & set(one):
            if at is None:
                return None
            found.append(asked[at])
    return found


class _Outward(Exception):
    """A node is triggered whose action concerns others than the Agent itself."""

    def __init__(self, node: Node) -> None:
        super().__init__(node.path)
        self.node = node


def _whole_path(execution: UnfinishedExecution | Own, path: Any) -> Any:
    """The path from the top level of the object that a path leads to, for a record; of one that leads nowhere, as far as it is known."""
    try:
        return execution.path(path) or path
    except WorldError:
        return path


def _is_file(world: World, path: str) -> bool:
    """Whether an object is a file or a folder of the work directory."""
    try:
        return world.resolve(path).backend == "workspace"
    except WorldError:
        return False


def _paths_in(world: World, content: Any) -> set[str]:
    """The paths from the top level that are values in a content, and the ids of the objects that are there."""
    if isinstance(content, (dict, list)):
        return set().union(*(_paths_in(world, one) for one in (content.values() if isinstance(content, dict) else content)))
    if not isinstance(content, str) or not content.startswith("/"):
        return set()
    try:
        obj = world.resolve(content)
    except WorldError:  # a link to what is not there holds the path itself
        return {content}
    return set() if obj is None else {content, obj.id}


def _content_at(world: World, path: str) -> tuple[str | None, dict[str, Any]]:
    """The id of the object at a path and its content; None and nothing if it is gone."""
    try:
        obj = world.resolve(path)
        return obj.id, world.content(obj)
    except NoSuchObject:
        return None, {}


def _open_records(execution: UnfinishedExecution) -> list[str]:
    """The records of what a tick triggered, or of the trigger that began a wake, that have no result yet. One of a leaf whose action goes on (`GOING_ON`) is not left by the tick: the next one waits
    for that."""
    world = execution.world
    paths = [execution.value["record"]] if execution.record.program == WAKE else [
        one.result["record"] for one in world.executions(execution.number, object=execution.object, program=TRIGGER)
        if isinstance(one.cause, Call) and one.cause.number == execution.number]
    going_on = {one["record"] for one in execution.content().get(GOING_ON, {}).values()}
    return [path for path in paths if path not in going_on and world.content(world.resolve(path))["result"] is None]


def _left_wake(execution: UnfinishedExecution) -> Wake:
    """A wake that went on when the world was closed, from what the world has of it: the situation from the record of the trigger; the node with
    its condition then from what was handed over with the execution; the calls, and whether the model had begun, from the content of the
    Agent; and where a call that succeeded led to from its own record."""
    world, value, own = execution.world, execution.value, execution.content()
    [begun] = world.executions(value["tick"] - 1, limit=1)
    told = begun.result.get("triggered") if isinstance(begun.result, dict) else None  # None if the tick was cut short too
    tick = Tick(UnfinishedExecution(world, begun, None, True), situation=situation.read(world.content(world.resolve(value["record"]))["situation"]),
                triggered=[one for one in told if isinstance(one, dict) and "node" in one and "result" in one] if isinstance(told, list) else [])
    queued, executed = execution.number in own.get(QUEUED, []), execution.number in own[EXECUTED]
    wake = Wake(tick, value["node"], value["record"], value["condition"], execution, begun=not queued, queued=queued,
                executed=executed, ended=INTERRUPTED if executed else NOT_BEGUN)
    wake.calls = [entry for entry in own[CONTEXTS].get(str(execution.number), []) if entry["from"] == "call"]
    made = [one for one in world.executions(execution.number) if isinstance(one.cause, Call) and one.cause.number == execution.number]
    for entry in wake.calls:
        path = entry["path"]
        if "failed" not in entry:
            while made and made[0].program != entry["program"]:
                made.pop(0)
            path = made.pop(0).path if made else path
        wake.made.append({name: value for name, value in context.for_record(entry).items() if name != "from"} | {"path": path})
    for entry in own.get(OWN_TOOLS, {}).get(str(execution.number), []):
        _made_by_own_tool(wake, entry)
    return wake
