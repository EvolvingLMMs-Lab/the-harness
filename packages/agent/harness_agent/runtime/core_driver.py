"""The driver of an identity on the new core: the loop of the design (WHITEPAPER-ghost-bot-v2.md section 3).

`make_driver` assembles the modules of the agent's side into the one thing `core_life.CoreDriverPort` names.
It decides nothing by itself. What is there comes from the records; how much the agent wants to go where,
whether it goes and when it looks again from `subjective_drive`; whether a use of the model was 爽 from
`thought_settlement`; what it does without the model from `learned_ways`; what the model is given and how
its answer is read from `model_front`. It names no object of the world: it works with those it is given.

One evaluation, `on_due`:

1. what the records settled since the last one is settled, and what follows from it (`_derive`);
2. every thing the agent can go to is a candidate, as the records and the field have it (`_candidates`);
3. the drive decides;
4. when it goes (`_visit`): it looks at the thing, which is a record; a stored way of exactly this situation
   is performed (`_replay`); without one the model is used once (`_think`) and what it chose is performed.

A visit is one burst. Its id is the cause (`kind: wake`) of everything the agent does in it.

What is true and what follows from it. Four things are written once and never made again:

* the world's record: that it looked (with what it kept of the going: the evaluation, what drew it there, what
  set it off, the conversation it is in, what it had to keep back) and what came of each action;
* `thoughts.jsonl` and `replays.jsonl`: that a burst used the model, or performed a stored way;
* `uses.jsonl`: for every use of the model `asked` (exactly what was put in front of it, and of which
  records), then `answered` (exactly what came back, and how it was read) or `failed`;
* `settlements.jsonl` and `drive-*`: the settlement's and the drive's own.

Everything else follows from them and is brought up to them in one place (`_derive`), at the start and before
each evaluation: the counts the drive works with, the uses its quota is held against, what the agent has seen,
which use left which way, whether a replay is settled. While it runs nothing is told to any of these directly, so a stop at any point loses
nothing: the next start derives what the last run would have. An evaluation that decided to go and has no look
in the world has not gone, and is due. What a burst was shown counts as seen once the model answered or a way
was performed; nothing that was begun is taken up again.
"""

from __future__ import annotations

import json
import os
import traceback
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from harness_agent.memory.learned_ways import LearnedWays, Situation, Way, WayAction, situation_of
from harness_agent.memory.thought_settlement import SettlementLog, Thought, ThoughtLog, settle
from harness_agent.memory.thought_states import NOT_SHUANG, PENDING, SHUANG
from harness_agent.places.world_substrate import (
    LOOKED,
    AimsActions,
    DeclaresActions,
    Forgets,
    SharedSubstrate,
    WorldEvent,
    WorldObject,
    WorldWrite,
    can_see,
    declared_place,
    declared_write,
    is_change,
    who_did,
    world_writes,
    write_follow_up_counts,
    written_texts,
)
from harness_agent.runtime.model_front import (
    EVERYONE,
    REJECTED_ARGUMENTS,
    Arrival,
    Conversation,
    DeclaredAction,
    Identity,
    ModelInput,
    Rejection,
    Said,
    Shown,
    audience_at_hand,
    build_model_input,
    may_appear,
    read_answer,
    record_appears,
    refuse_behaviour_instructions,
)
from harness_agent.tree.subjective_drive import (
    GO,
    Candidate,
    DriveState,
    Evaluation,
    PriceTrigger,
    Quota,
    QuotaTrigger,
    RecordTrigger,
    SubjectiveDrive,
)

USES_FILENAME = "uses.jsonl"
REPLAYS_FILENAME = "replays.jsonl"
THOUGHTS_FILENAME = "thoughts.jsonl"
SETTLEMENTS_FILENAME = "settlements.jsonl"
WAYS_DIRECTORY = "ways"

# The answer of `due` when something new is there: a moment that has passed, whatever the time is.
NOW = 0.0
# The outcome of an action its object raised at: the object leaves no receipt, the agent gets this one.
RAISED = "err:raised"

ModelFunction = Callable[[str, str, str], str]
# The quota at a time: the period it is given for and the uses of the model in it; None when there is no finite one.
QuotaFunction = Callable[[float], Quota | None]


class _Journal:
    """A file of JSON rows, one a line, that is only appended to. A last line cut off by a stop was never written."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.touch()
        with open(path, "r+b") as fh:
            data = fh.read()
            whole = data[: data.rfind(b"\n") + 1]
            if len(whole) < len(data):
                fh.truncate(len(whole))
        self._whole = whole

    def rows(self) -> list[dict[str, Any]]:
        """The rows there were at the start. They are given once and not kept."""
        whole, self._whole = self._whole, b""
        return [json.loads(line) for line in whole.split(b"\n") if line]

    def append(self, row: Mapping[str, Any]) -> None:
        with open(self.path, "ab") as fh:
            fh.write((json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())


class CoreDriver:
    """See the module. Everything is called on one thread; the time is the world's, and nothing is waited for."""

    def __init__(self, *, agent_id: str, name: str, self_description: str, substrate: SharedSubstrate, topology: Any,
                 field: Any, objects: Mapping[str, WorldObject], quota: QuotaFunction, model: ModelFunction,
                 state_dir: Path | str) -> None:
        self._me = agent_id
        self._identity = Identity(agent_id, name, self_description)
        self._substrate, self._topology, self._field = substrate, topology, field
        self._objects = dict(objects)
        self._quota, self._model = quota, model
        # A text that tells the agent how to behave is found here, before anything runs, not at a visit.
        refuse_behaviour_instructions("", [a for thing in self._objects for a in self._actions_of(thing)])

        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self._thoughts = ThoughtLog(directory / THOUGHTS_FILENAME)
        self._settlements = SettlementLog(directory / SETTLEMENTS_FILENAME)
        self._uses = _Journal(directory / USES_FILENAME)
        self._replays = _Journal(directory / REPLAYS_FILENAME)
        # What the model chose, by burst, of every use that was answered.
        used = self._uses.rows()
        self._chosen = {row["burst"]: tuple(WayAction(**a) for a in row["accepted"]) for row in used if row["op"] == "answered"}
        self._told_of = {row["thought"] for row in used if row["op"] in ("asked", "failed")}
        rows = self._replays.rows()
        self._replayed = {row["burst"]: row["way"] for row in rows if row["op"] == "replayed"}
        self._settled_replays = {row["burst"] for row in rows if row["op"] == "settled"}

        # Derived (`_derive`), and never written: each start makes it anew.
        self._state = DriveState(None, agent_id=agent_id)
        self._derived = 0  # the last record it was derived from
        self._looks: dict[str, WorldEvent] = {}  # by burst
        self._acted: dict[str, list[WorldEvent]] = {}  # by burst, the record of each action, in order
        self._seen: dict[str, int] = {}  # thing -> the last look whose content it was shown
        self._kept_back: dict[str, tuple[int, ...]] = {}  # thing -> the records it could not be shown then
        self._gone_to = 0  # the last evaluation it went after
        self._kept = set()  # the thoughts whose way has been kept, or was not to be

        self._drive = SubjectiveDrive(self._state, directory)
        self._open_ways = lambda: LearnedWays(directory / WAYS_DIRECTORY, agent_id, clock=substrate.now)
        self._ways = self._open_ways()  # it holds its directory from here to `close`
        try:
            events = substrate.events_since(0)
            self._derive(events)
            self._noted = max((ev.seq for ev in events if can_see(agent_id, ev)), default=0)
        except BaseException:
            self._ways.close()
            raise

    # -- the port --------------------------------------------------------------------------

    def on_record(self, event: WorldEvent) -> None:
        """Take note of a record the agent can see: an evaluation is wanted."""
        if event.seq > self._noted and can_see(self._me, event):
            self._noted = event.seq

    def due(self) -> float | None:
        """`NOW` when there are records not decided on, when an evaluation decided to go and it has not gone, and
        when the quota is no longer the one the last evaluation was made under; otherwise the moment the quota
        allows what it wanted most then, otherwise nothing. Without a finite quota there is no moment at all."""
        quota = self._quota(self._substrate.now())
        if quota is None:
            return None
        if self._noted > self._drive.decided or self._not_gone() or self._quota_changed(quota):
            return NOW
        return self._drive.moment(quota)

    def on_due(self, now: float) -> None:
        due = self.due()
        now = max(now, self._substrate.now())
        quota = self._quota(now)
        if due is None or now < due or quota is None:
            return
        events = self._substrate.events_since(0)
        self._noted = max([self._noted, *(ev.seq for ev in events if can_see(self._me, ev))])
        self._settlements.update(self._thoughts.thoughts(), events)
        self._derive(events)
        decided = self._drive.decided
        if self._not_gone():  # the process ended between the decision and the look
            before = [e.trigger["position"] for e in self._drive.evaluations()[:-1] if e.trigger["kind"] == "record"]
            self._visit(self._drive.last, max(before, default=0))
            return
        trigger = (RecordTrigger(self._noted) if self._noted > decided
                   else QuotaTrigger() if self._quota_changed(quota) else PriceTrigger())
        evaluation = self._drive.evaluate(now=now, trigger=trigger, candidates=self._candidates(events), quota=quota)
        if evaluation is not None and evaluation.decision == GO:
            self._visit(evaluation, decided)

    def _quota_changed(self, quota: Quota) -> bool:
        last = self._drive.last
        return last is not None and last.quota != quota.to_dict()

    def _not_gone(self) -> bool:
        last = self._drive.last
        return last is not None and last.decision == GO and last.number > self._gone_to

    def close(self) -> None:
        """Give up the store of ways, the one thing held between two calls."""
        self._ways.close()

    # -- 1. what follows from what is written ------------------------------------------------

    def _derive(self, events: Sequence[WorldEvent]) -> None:
        """Bring everything that follows up to the record and the logs. Doing it again changes nothing."""
        thoughts = {t.burst: t for t in self._thoughts.thoughts()}
        for ev in events:
            if ev.seq <= self._derived or ev.actor_id != self._me or ev.caused_by is None or ev.caused_by["kind"] != "wake":
                continue
            burst = ev.caused_by["ref_id"]
            thought = thoughts.get(burst)
            if ev.kind == LOOKED:
                self._looks[burst] = ev
                self._gone_to = max(self._gone_to, ev.payload["evaluation"])
                self._state.record_look(ev.source_id, position=ev.seq)
                if thought is not None:
                    self._state.record_thought_needed(thought.thought_id, ev.source_id)
                if burst in self._chosen or burst in self._replayed:
                    self._seen[ev.source_id] = ev.seq
                    self._kept_back[ev.source_id] = tuple(ev.payload["kept_back"])
            elif ev.action and burst in self._looks:
                self._acted.setdefault(burst, []).append(ev)
                if thought is not None:
                    self._state.record_thought_touched(thought.thought_id, ev.source_id)
        self._derived = events[-1].seq if events else 0

        self._count_uses(thoughts)
        for thought in thoughts.values():
            if thought.thought_id not in self._told_of:  # what is put in front of the model is logged before it is asked
                self._no_answer(thought, "the process ended before the model was asked")

        burst_of = {t.thought_id: burst for burst, t in thoughts.items()}
        changes = self._settlements.changes()
        for thought_id, state in {change.thought_id: change.after for change in changes}.items():
            self._state.record_thought_state(thought_id, state)
        try:
            for change in changes:
                if change.after == SHUANG and change.thought_id not in self._kept:
                    self._keep_way(change.thought_id, burst_of[change.thought_id])
                    self._kept.add(change.thought_id)
            self._settle_replays(events)
        except OSError:
            # The store takes no more changes until it is opened again, which settles what the failed write left.
            self._ways.close()
            self._ways = self._open_ways()
            raise

    def _count_uses(self, thoughts: Mapping[str, Thought]) -> None:
        """Tell the drive of every use of the model, answered or not, once, with the evaluation that led to it."""
        counted = {use.use_id for use in self._drive.uses()}
        missing = [(burst, t) for burst, t in thoughts.items() if t.thought_id not in counted]
        if not missing:
            return
        last = self._drive.last
        of = {last.number: last} if last is not None else {}
        if any(self._looks[burst].payload["evaluation"] not in of for burst, _ in missing):
            of = {evaluation.number: evaluation for evaluation in self._drive.evaluations()}
        for burst, thought in missing:
            self._drive.record_use(of[self._looks[burst].payload["evaluation"]], at=thought.ts, use_id=thought.thought_id)

    def _keep_way(self, thought_id: str, burst: str) -> None:
        """Store what the burst of a use settled 爽 performed. A situation whose way was retired needs thought
        again: only a use that came after the replay that retired it leaves a new one."""
        situation, performed = self._situation(burst), self._performed(burst)
        if situation is None or not performed:
            return
        at = self._looks[burst].seq
        if any(w.situation == situation and w.thought_id != thought_id and (w.active or self._looks[w.retired_by].seq > at)
               for w in self._ways.ways()):
            return
        self._ways.store(thought_id, SHUANG, situation, performed)

    def _situation(self, burst: str) -> Situation | None:
        """The situation a burst was in, from its look and the record that set it off; `None` when it was in none."""
        look = self._looks[burst]
        trigger = None if look.payload["set_off_by"] is None else self._substrate.get_event(look.payload["set_off_by"])
        return situation_of(self._me, trigger, look) if trigger is not None and look.prev_state_key else None

    def _performed(self, burst: str) -> list[WayAction]:
        """What a burst that used the model did of what was chosen, as it was asked: each action has one record,
        in the same order. One its object raised at did not happen."""
        return [action for action, ev in zip(self._chosen.get(burst, ()), self._acted.get(burst, ()))
                if ev.outcome_key != RAISED]

    def _settle_replays(self, events: Sequence[WorldEvent]) -> None:
        """A replay is no use of the model and is in no log of them. Whether what it left was followed or given
        up is judged by the same rule, for which it stands in as a use that was needed. One that left nothing
        had nothing to be given up: it stays open, and its way stands."""
        waiting = [burst for burst in self._replayed if burst not in self._settled_replays]
        if not waiting:
            return
        stand_in = [Thought(burst, self._me, self._looks[burst].ts, burst, True) for burst in waiting]
        left = [w for w in world_writes(events) if w.writer == self._me]
        for burst, settlement in settle(stand_in, events, max(ev.ts for ev in events)).items():
            if settlement.state == PENDING or (settlement.state == NOT_SHUANG and not any(
                    w.burst == burst and w.event.ts <= settlement.decided.ts for w in left)):
                continue
            way = self._replayed[burst]
            self._ways.replay_settled(way, burst, settlement.state)
            retired = any(w.thought_id == way and w.retired_by == burst for w in self._ways.ways())
            self._replays.append({"op": "settled", "burst": burst, "way": way, "state": settlement.state,
                                  "ts": settlement.decided.ts, "by": settlement.decided.by,
                                  "ref_id": settlement.decided.ref_id, "retired": retired})
            self._settled_replays.add(burst)

    # -- 2. what there is -------------------------------------------------------------------

    def _candidates(self, events: Sequence[WorldEvent]) -> list[Candidate]:
        who, counts = who_did(events), write_follow_up_counts(events)
        out = []
        for thing in sorted(self._objects):
            writes, followed = counts.get(thing, (0, 0))
            changes = self._changes(thing, events, who)
            out.append(Candidate(thing, self._field.broadcast_of(thing), changes=sum(self._is_new(thing, ev) for ev in changes),
                                 all_changes=len(changes), writes=writes, followed=followed))
        return out

    def _changes(self, thing: str, events: Iterable[WorldEvent], who: Mapping[str, str | None]) -> list[WorldEvent]:
        """The changes at a thing that the agent can see and did not make, in order."""
        return [ev for ev in events if ev.source_id == thing and who[ev.event_id] != self._me and is_change(ev)
                and can_see(self._me, ev)]

    def _is_new(self, thing: str, ev: WorldEvent) -> bool:
        """Whether the agent has not been shown a record at a thing."""
        return ev.seq > self._seen.get(thing, 0) or ev.seq in self._kept_back.get(thing, ())

    # -- 4. a visit ---------------------------------------------------------------------------

    def _visit(self, evaluation: Evaluation, decided: int) -> None:
        thing = str(evaluation.winner)
        burst = f"burst-{uuid.uuid4().hex}"
        with self._substrate.exclusive():  # what is new, and the look, are of one moment
            events = self._substrate.events_since(0)
            who = who_did(events)
            gone = self._gone_things(events)
            there = [ev for ev in events if gone.isdisjoint((declared_write(ev) or ((), ""))[0])]
            writes = [w for w in world_writes(events) if gone.isdisjoint(w.wrote)]

            unseen = [ev for ev in self._changes(thing, there, who) if self._is_new(thing, ev)]
            # The first it has not seen that was written into a conversation not everyone can see, or the first of
            # all. What everyone can see is shown whoever is present, so it is not passed over by that.
            drew = next((ev for ev in unseen if _private_place(ev)), unseen[0] if unseen else None)
            conversation = self._conversation(drew or self._left_waiting(thing, writes), there, who, gone)
            own = [ev for ev in there if ev.source_id == thing and self._is_new(thing, ev) and self._own_doing(ev, who)]
            arrived = sorted([*unseen, *own], key=lambda ev: ev.seq)
            shown = {ev.seq for ev in arrived if record_appears(ev, who[ev.event_id], self._me, thing, conversation)}
            set_off_by = drew or self._set_off_by(evaluation, decided, events, who)
            view, look = self._substrate.look(self._me, thing, caused_by=_wake(burst), note={
                "evaluation": evaluation.number,
                "drawn_by": None if drew is None else drew.seq,
                "set_off_by": None if set_off_by is None else set_off_by.seq,
                "conversation": None if conversation is None else conversation.id,
                # What belongs to another conversation is not lost: it stays new until that is the one at hand.
                "kept_back": [ev.seq for ev in arrived if ev.seq not in shown and ev is not drew
                              and (_private_place(ev) if ev in unseen else ev.payload.get("ok") is False)]})
        self._gone_to = evaluation.number
        self._looks[burst] = look

        situation = self._situation(burst)
        way = None if situation is None else self._ways.lookup(situation)
        if way is not None:
            self._replay(way, burst, look, conversation)
            return
        place = None if view is None else Shown(thing, view, self._objects[thing].spec().vis)
        self._think(burst, place, look, shown, conversation, lambda: self._describe(
            place, look, arrived, who, writes, conversation, [Arrival(ev, who[ev.event_id]) for ev in events], gone))

    def _gone_things(self, events: Iterable[WorldEvent]) -> set[str]:
        """What was written and is no longer there, as each object that lets go of things says."""
        gone: set[str] = set()
        for thing, obj in self._objects.items():
            if isinstance(obj, Forgets):
                gone |= obj.gone({(left, declared_place(ev)) for ev in events if ev.source_id == thing
                                  and can_see(self._me, ev) for left in (declared_write(ev) or ((), ""))[0]})
        return gone

    def _own_doing(self, ev: WorldEvent, who: Mapping[str, str | None]) -> bool:
        """Whether a record tells what came of something the agent did: its action, a change that followed from
        it, or a look that failed."""
        if who[ev.event_id] != self._me:
            return False
        if ev.kind == LOOKED:
            return ev.payload.get("ok") is False
        return is_change(ev) or (bool(ev.action) and ev.caused_by is not None and ev.caused_by["kind"] == "wake")

    def _set_off_by(self, evaluation: Evaluation, decided: int, events: Iterable[WorldEvent],
                    who: Mapping[str, str | None]) -> WorldEvent | None:
        """The record that set the burst off, when nothing at the thing itself did: the latest new one that
        is not the agent's own doing. Its own doing sets it off too, but is no situation to act in without
        thought: what it did would be the reason to do it again, with nothing in between."""
        if evaluation.trigger["kind"] != "record":
            return None
        found = [ev for ev in events if decided < ev.seq <= evaluation.trigger["position"]
                 and can_see(self._me, ev) and who[ev.event_id] != self._me]
        return found[-1] if found else None

    def _left_waiting(self, thing: str, writes: Iterable[WorldWrite]) -> WorldEvent | None:
        """The last thing the agent wrote there in a use of the model that is not settled: what brings it back
        when nothing new is there."""
        pending = {t.burst for t in self._thoughts.thoughts() if self._state.thought_state(t.thought_id) == PENDING}
        found = [w.event for w in writes if w.writer == self._me and w.event.source_id == thing
                 and w.burst in pending and w.followed_since is None]
        return found[-1] if found else None

    def _conversation(self, record: WorldEvent | None, events: Iterable[WorldEvent], who: Mapping[str, str | None],
                      gone: set[str]) -> Conversation | None:
        """The conversation a record was written into, under the name the record gives it, from the records
        written into the same place, and who can see it; ``None`` for a record that is in no such place."""
        place = "" if record is None else declared_place(record)
        if not place:
            return None
        there = [ev for ev in events if can_see(self._me, ev) and declared_write(ev) is not None
                 and (declared_place(ev) == place or place in declared_write(ev)[0])]
        vis = there[-1].vis
        if EVERYONE not in vis and self._me not in vis:
            return None
        present = audience_at_hand(self._me, Conversation(place, vis, ()))
        return Conversation(place, vis, tuple(
            Said(who[ev.event_id] or "", text, thing) for ev in there
            if may_appear(ev.vis, self._me, present, who=who[ev.event_id], here=True)
            for thing, text in written_texts(ev) if thing not in gone))

    def _actions_of(self, thing: str) -> list[DeclaredAction]:
        obj = self._objects[thing]
        declared = obj.declared_actions(self._me) if isinstance(obj, DeclaresActions) else ()
        return [DeclaredAction(thing, a["action"], a["description"], a["parameters"]) for a in declared]

    def _think(self, burst: str, place: Shown | None, look: WorldEvent, shown: Iterable[int],
               conversation: Conversation | None, describe: Callable[[], ModelInput]) -> None:
        """One use of the model, recorded before it is made and before anything it leads to. One that gives
        nothing, whatever the reason, is a use all the same: it is logged, and nothing is done in its place."""
        thought = Thought(f"thought-{uuid.uuid4().hex}", self._me, look.ts, burst, True)
        self._thoughts.append(thought)
        row = {"thought": thought.thought_id, "burst": burst}
        try:
            if place is None:
                raise RuntimeError(f"{look.source_id} could not show itself: {look.payload['error']}")
            given = describe()
            self._told_of.add(thought.thought_id)
            self._uses.append({
                "op": "asked", **row, "ts": thought.ts, "thing": place.id, "look": look.seq, "arrived": sorted(shown),
                "conversation": None if conversation is None else conversation.id,
                "present": sorted(audience_at_hand(self._me, conversation)),
                "system": given.system, "description": given.description, "actions": given.actions})
            raw = self._model(given.system, given.description, given.actions)
        except Exception as exc:  # noqa: BLE001 - it is logged
            self._no_answer(thought, f"{type(exc).__name__}: {exc}")
            traceback.print_exception(exc)
            return
        # The whole answer is read, and known to be one the records have a form for, before any of it is done.
        answer, actions = read_answer(raw, given.offered), []
        rejection = answer.rejection
        try:
            actions = [WayAction(a.object_id, a.action, a.arguments, a.references) for a in answer.actions]
        except ValueError as exc:
            rejection = Rejection(REJECTED_ARGUMENTS, str(exc))
        self._uses.append({"op": "answered", **row, "raw": raw, "accepted": [asdict(a) for a in actions],
                           "rejection": None if rejection is None else asdict(rejection)})
        self._chosen[burst] = tuple(actions)
        for action in actions:
            self._perform(burst, action, look, conversation)

    def _no_answer(self, thought: Thought, why: str) -> None:
        self._told_of.add(thought.thought_id)
        self._uses.append({"op": "failed", "thought": thought.thought_id, "burst": thought.burst, "ts": thought.ts, "error": why})

    def _describe(self, place: Shown, look: WorldEvent, arrived: Sequence[WorldEvent], who: Mapping[str, str | None],
                  writes: Sequence[WorldWrite], conversation: Conversation | None, known: Sequence[Arrival],
                  gone: Iterable[str]) -> ModelInput:
        """What 7.6 puts in front of the model, and nothing else. What of it appears is the front's to say."""
        near = [Shown(n.node_id, n.state_summary.get("view") or {}, self._topology.vis_of(n.node_id))
                for n in self._topology.expose_neighbors(place.id, t=look.ts, vis_filter=self._me)]
        return build_model_input(
            self._identity, place,
            arrived=[Arrival(ev, who[ev.event_id]) for ev in arrived],
            neighbours=near,
            own_writes=writes,
            conversation=conversation,
            known=known,
            gone=gone,
            actions=[a for thing in (place.id, *(n.id for n in near)) if thing in self._objects
                     for a in self._actions_of(thing)])

    def _replay(self, way: Way, burst: str, look: WorldEvent, conversation: Conversation | None) -> None:
        self._replays.append({"op": "replayed", "burst": burst, "way": way.thought_id})
        self._replayed[burst] = way.thought_id
        for action in way.actions:
            self._perform(burst, action, look, conversation)

    def _perform(self, burst: str, action: WayAction, look: WorldEvent, conversation: Conversation | None) -> None:
        """Ask one action of its object. One the object raises at leaves no receipt, so that is recorded for the
        agent: every action has one result it can read. It belongs to the place the action was aimed at, or, when
        that is not there, to the conversation the words were found in."""
        def recorded() -> int:
            return sum(ev.actor_id == self._me and bool(ev.action) and ev.caused_by == _wake(burst)
                       for ev in self._substrate.events_since(look.seq))

        before = recorded()
        try:
            self._substrate.invoke_object(self._me, action.object_id, action.action, action.args,
                                          caused_by=_wake(burst), target_ids=action.target_ids)
        except Exception as exc:  # noqa: BLE001 - what an object raises is a result, whatever it is
            if recorded() > before:  # it was done, and its record says so; what failed came after
                traceback.print_exception(exc)
                return
            obj = self._objects.get(action.object_id)
            place = obj.place_of(self._me, action.action, action.args) if isinstance(obj, AimsActions) else ""
            if place is None:
                place = "" if conversation is None else conversation.id
            self._substrate.emit_event(WorldEvent(
                seq=0, ts=self._substrate.now(), kind="object.invoked", actor_id=self._me, source_id=action.object_id,
                action=action.action, outcome_key=RAISED, vis=(self._me,), caused_by=_wake(burst),
                payload={"ok": False, "args": action.args, "error": str(exc) or type(exc).__name__,
                         "data": {"wrote_in": place} if place else {}}))


def _private_place(ev: WorldEvent) -> str:
    """The conversation a record was written into that not everyone can see; ``""`` when there is none."""
    return "" if EVERYONE in ev.vis else declared_place(ev)


def _wake(burst: str) -> dict[str, str]:
    return {"kind": "wake", "ref_id": burst}


def make_driver(*, agent_id: str, name: str, self_description: str, substrate: SharedSubstrate, topology: Any, field: Any,
                objects: Mapping[str, WorldObject], quota: QuotaFunction, model: ModelFunction,
                state_dir: Path | str) -> CoreDriver:
    """The driver `core_life.DRIVER_FACTORY` names."""
    return CoreDriver(agent_id=agent_id, name=name, self_description=self_description, substrate=substrate,
                      topology=topology, field=field, objects=objects, quota=quota, model=model,
                      state_dir=state_dir)


__all__ = ["CoreDriver", "make_driver"]
