"""The driver of an identity on the new core: the loop of the design (WHITEPAPER-ghost-bot-v2.md section 3).

`make_driver` assembles the modules of the agent's side into the one thing `core_life.CoreDriverPort` names.
It decides nothing by itself. What is there comes from the records; how much the agent wants to go where,
whether it goes and when it looks again from `subjective_drive`; whether a use of the model was 爽 from
`thought_settlement`; what it does without the model from `learned_ways`; what the model is given and how
its answer is read from `model_front`. It names no object of the world: it works with those it is given.

One evaluation, `on_due`:

1. what the records settled since the last one is settled (`_settle`);
2. every thing the agent can go to is a candidate, as the records and the field have it (`_candidates`);
3. the drive decides;
4. when it goes (`_visit`): it looks at the thing, which is a record; a stored way of exactly this situation
   is performed (`_replay`); without one the model is used once (`_think`) and what it chose is performed.

A visit is one burst. Its id is the cause (`kind: wake`) of everything the agent does in it.

What it keeps, all under the directory it is given, the `.jsonl` files only ever appended to:

* `bursts.jsonl`: `went` (which evaluation led where), `looked` (the look, what drew it there, the
  situation, the conversation it is in) and one `did` for every action asked of an object;
* `uses.jsonl`: for every use of the model `asked` (exactly what was put in front of it, and of which
  records), then `answered` (exactly what came back, and how it was read) or `failed`;
* `replays.jsonl`: `replayed`, and later `settled`, for every burst that performed a stored way;
* `thoughts.jsonl`, `settlements.jsonl`, `ways/`, `drive-*`: the modules' own;
* `driver.json`: the records it has not been shown yet although it looked since (`withheld`).

A stop at any point leaves these files so that the next start continues from them: nothing that was begun
is taken up again, and a use of the model that was interrupted has left nothing.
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

from harness.sdk import atomic_read_text, atomic_write
from harness_agent.memory.learned_ways import LearnedWays, Situation, Way, WayAction, situation_of
from harness_agent.memory.thought_settlement import SettlementLog, Thought, ThoughtLog, settle
from harness_agent.memory.thought_states import NOT_SHUANG, PENDING, SHUANG
from harness_agent.places.world_substrate import (
    DeclaresActions,
    SharedSubstrate,
    WorldEvent,
    WorldObject,
    WorldWrite,
    can_see,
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
    STATE_FILENAME,
    Candidate,
    DriveState,
    Evaluation,
    PriceTrigger,
    RecordTrigger,
    SubjectiveDrive,
)

SCHEMA = "core-driver-v1"
BURSTS_FILENAME = "bursts.jsonl"
USES_FILENAME = "uses.jsonl"
REPLAYS_FILENAME = "replays.jsonl"
THOUGHTS_FILENAME = "thoughts.jsonl"
SETTLEMENTS_FILENAME = "settlements.jsonl"
KEPT_FILENAME = "driver.json"
WAYS_DIRECTORY = "ways"

# The answer of `due` when something new is there: a moment that has passed, whatever the time is.
NOW = 0.0
# The outcome of an action its object refused by raising: the object leaves no receipt, the agent gets this one.
REFUSED = "err:refused"

ModelFunction = Callable[[str, str, str], str]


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
    """See the module. Everything is called on one thread; no clock is read and nothing is waited for."""

    def __init__(self, *, agent_id: str, name: str, self_description: str, substrate: SharedSubstrate, topology: Any,
                 field: Any, objects: Mapping[str, WorldObject], dynamics: Any, model: ModelFunction,
                 state_dir: Path | str, clock: Callable[[], float]) -> None:
        self._me = agent_id
        self._identity = Identity(agent_id, name, self_description)
        self._substrate, self._topology, self._field = substrate, topology, field
        self._objects = dict(objects)
        self._dynamics, self._model = dynamics, model
        # A text that tells the agent how to behave is found here, before anything runs, not at a visit.
        refuse_behaviour_instructions("", [a for thing in self._objects for a in self._actions_of(thing)])

        directory = Path(state_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self._thoughts = ThoughtLog(directory / THOUGHTS_FILENAME)
        self._settlements = SettlementLog(directory / SETTLEMENTS_FILENAME)
        self._open_ways = lambda: LearnedWays(directory / WAYS_DIRECTORY, agent_id, clock=clock)
        self._state = DriveState(directory / STATE_FILENAME, agent_id=agent_id)
        self._drive = SubjectiveDrive(self._state, dynamics, directory)
        self._bursts = _Journal(directory / BURSTS_FILENAME)
        self._uses = _Journal(directory / USES_FILENAME)
        self._replays = _Journal(directory / REPLAYS_FILENAME)
        self._situations: dict[str, Situation] = {}  # burst -> the situation it was in, when it was in one
        self._did: dict[str, list[WayAction]] = {}  # burst -> what it performed, as asked, in order
        self._to_store: dict[str, str] = {}  # thought -> its burst, of those settled 爽 whose way is not stored yet
        self._unsettled: dict[str, dict[str, Any]] = {}  # burst -> its row, of the replays not settled yet
        self._kept_path = directory / KEPT_FILENAME
        self._withheld: dict[str, list[int]] = {}
        self._load_kept()
        self._take_up()
        self._noted = max((ev.seq for ev in substrate.events_since(0, actor_id=agent_id)), default=0)
        self._ways = self._open_ways()  # last: it holds its directory from here to `close`

    # -- the port --------------------------------------------------------------------------

    def on_record(self, event: WorldEvent) -> None:
        """Take note of a record the agent can see: an evaluation is wanted."""
        if event.seq > self._noted and can_see(self._me, event):
            self._noted = event.seq

    def due(self) -> float | None:
        """`NOW` when there are records not decided on, otherwise the moment the last evaluation computed,
        otherwise nothing."""
        return NOW if self._noted > self._drive.decided else self._drive.next_look

    def on_due(self, now: float) -> None:
        due = self.due()
        if due is None or now < due:
            return
        events = self._substrate.events_since(0)
        visible = [ev for ev in events if can_see(self._me, ev)]
        decided = self._drive.decided
        self._noted = max([self._noted, *(ev.seq for ev in visible)])
        trigger = RecordTrigger(self._noted) if self._noted > decided else PriceTrigger()
        self._settle(events)
        evaluation = self._drive.evaluate(now=now, trigger=trigger, candidates=self._candidates(events))
        if evaluation is not None and evaluation.decision == GO:
            self._visit(evaluation, decided)

    def close(self) -> None:
        """Give up the store of ways, the one thing held between two calls."""
        self._ways.close()

    # -- 1. what the records settled --------------------------------------------------------

    def _settle(self, events: Sequence[WorldEvent]) -> None:
        thoughts = self._thoughts.thoughts()
        changes = self._settlements.update(thoughts, events)
        self._tell_states()
        burst_of = {t.thought_id: t.burst for t in thoughts}
        for change in changes:
            burst = burst_of[change.thought_id]
            if change.after == SHUANG and burst in self._situations and self._did.get(burst):
                self._to_store[change.thought_id] = burst
        try:
            for thought_id, burst in list(self._to_store.items()):
                self._ways.store(thought_id, SHUANG, self._situations[burst], self._did[burst])
                del self._to_store[thought_id]
            self._settle_replays(events)
        except OSError:
            # The store takes no more changes until it is opened again, which settles what the failed write left.
            # What it was being told is told again by the next evaluation: it is not marked as told.
            self._ways.close()
            self._ways = self._open_ways()
            raise

    def _tell_states(self) -> None:
        """Give the drive the state every thought is in now. Telling it again changes nothing."""
        states = {change.thought_id: change.after for change in self._settlements.changes()}
        for thought_id, state in states.items():
            self._state.record_thought_state(thought_id, state)

    def _settle_replays(self, events: Sequence[WorldEvent]) -> None:
        """A replay is no use of the model and is in no log of them. Whether what it left was followed or given
        up is judged by the same rule, for which it stands in as a use that was needed. One that left nothing
        had nothing to be given up: it stays open, and its way stands."""
        if not self._unsettled or not events:
            return
        stand_in = [Thought(burst, self._me, row["ts"], burst, True) for burst, row in self._unsettled.items()]
        left = [w for w in world_writes(events) if w.writer == self._me]
        for burst, settlement in settle(stand_in, events, max(ev.ts for ev in events)).items():
            if settlement.state == PENDING or (settlement.state == NOT_SHUANG and not any(
                    w.burst == burst and w.event.ts <= settlement.decided.ts for w in left)):
                continue
            way = self._unsettled[burst]["way"]
            retired = self._ways.replay_settled(way, burst, settlement.state)
            del self._unsettled[burst]
            self._replays.append({"op": "settled", "burst": burst, "way": way, "state": settlement.state,
                                  "ts": settlement.decided.ts, "by": settlement.decided.by,
                                  "ref_id": settlement.decided.ref_id, "retired": retired})

    # -- 2. what there is -------------------------------------------------------------------

    def _candidates(self, events: Sequence[WorldEvent]) -> list[Candidate]:
        who, counts = who_did(events), write_follow_up_counts(events)
        out = []
        for thing in sorted(self._objects):
            writes, followed = counts.get(thing, (0, 0))
            out.append(Candidate(thing, self._field.broadcast_of(thing), len(self._unseen(thing, events, who)),
                                 writes, followed))
        return out

    def _unseen(self, thing: str, events: Iterable[WorldEvent], who: Mapping[str, str | None]) -> list[WorldEvent]:
        """The changes at a thing the agent did not make and has not been shown, in order."""
        last, withheld = self._state.history(thing).last_look or 0, self._withheld.get(thing, ())
        return [ev for ev in events if ev.source_id == thing and (ev.seq > last or ev.seq in withheld)
                and who[ev.event_id] != self._me and is_change(ev) and can_see(self._me, ev)]

    # -- 4. a visit ---------------------------------------------------------------------------

    def _visit(self, evaluation: Evaluation, decided: int) -> None:
        thing = str(evaluation.winner)
        burst = f"burst-{uuid.uuid4().hex}"
        self._bursts.append({"op": "went", "burst": burst, "evaluation": evaluation.number, "thing": thing,
                             "now": evaluation.now})
        view, look = self._substrate.look(self._me, thing, caused_by=_wake(burst))
        events = [ev for ev in self._substrate.events_since(0) if ev.seq < look.seq]
        who, writes = who_did(events), world_writes(events)

        unseen = self._unseen(thing, events, who)
        # The first it has not seen that was written into a conversation not everyone can see, or the first of
        # all. What everyone can see is shown whoever is present, so it is not passed over by that.
        drew = next((ev for ev in unseen if _private_place(ev)), unseen[0] if unseen else None)
        conversation = self._conversation(drew or self._left_waiting(thing, writes), events, who)
        last = self._state.history(thing).last_look or 0
        new = {ev.seq: ev for ev in unseen} | {
            ev.seq: ev for ev in events if ev.source_id == thing and ev.seq > last and self._own_doing(ev, who)}
        arrived = [ev for _, ev in sorted(new.items())]
        shown = {ev.seq for ev in arrived if record_appears(ev, who[ev.event_id], self._me, thing, conversation)}

        trigger = drew or self._set_off_by(evaluation, decided, events, who)
        situation = None if trigger is None else situation_of(self._me, trigger, look)
        self._bursts.append({
            "op": "looked", "burst": burst, "thing": thing, "look": look.seq,
            "drawn_by": None if drew is None else drew.seq,
            "situation": None if situation is None else asdict(situation),
            "conversation": None if conversation is None else {"id": conversation.id, "vis": list(conversation.vis)},
            "present": sorted(audience_at_hand(self._me, conversation))})
        if situation is not None:
            self._situations[burst] = situation
        # What belongs to another conversation is not lost: it stays unseen, and is counted as such, until that
        # conversation is the one at hand.
        self._withhold(thing, [ev.seq for ev in unseen if ev is not drew and ev.seq not in shown and _private_place(ev)])
        self._state.record_look(thing, position=look.seq)

        way = None if situation is None else self._ways.lookup(situation)
        if way is not None:
            self._replay(way, burst, look)
        else:
            self._think(burst, Shown(thing, view, self._objects[thing].spec().vis), look, arrived, shown, who, writes,
                        conversation)

    def _own_doing(self, ev: WorldEvent, who: Mapping[str, str | None]) -> bool:
        """Whether a record tells what came of something the agent did: its action, or a change that followed from it."""
        if who[ev.event_id] != self._me:
            return False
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

    def _conversation(self, record: WorldEvent | None, events: Iterable[WorldEvent],
                      who: Mapping[str, str | None]) -> Conversation | None:
        """The conversation a record was written into, under the name the record gives it, from the records
        written into the same place, and who can see it; ``None`` for a record that is in no such place."""
        place = "" if record is None else (declared_write(record) or ((), ""))[1]
        if not place:
            return None
        there = []
        for ev in events:
            wrote, wrote_in = declared_write(ev) or ((), "")
            if can_see(self._me, ev) and (wrote_in == place or place in wrote):
                there.append(ev)
        vis = there[-1].vis
        if EVERYONE not in vis and self._me not in vis:
            return None
        present = audience_at_hand(self._me, Conversation(place, vis, ()))
        return Conversation(place, vis, tuple(
            Said(who[ev.event_id] or "", text, thing) for ev in there
            if may_appear(ev.vis, self._me, present, who=who[ev.event_id], here=True) for thing, text in written_texts(ev)))

    def _actions_of(self, thing: str) -> list[DeclaredAction]:
        obj = self._objects[thing]
        declared = obj.declared_actions(self._me) if isinstance(obj, DeclaresActions) else ()
        return [DeclaredAction(thing, a["action"], a["description"], a["parameters"]) for a in declared]

    def _think(self, burst: str, place: Shown, look: WorldEvent, arrived: Sequence[WorldEvent], shown: Iterable[int],
               who: Mapping[str, str | None], writes: Sequence[WorldWrite], conversation: Conversation | None) -> None:
        """One use of the model, recorded before it is made and before anything it leads to. One that gives
        nothing, whatever the reason, is a use all the same: it is logged, and nothing is done in its place."""
        thought = Thought(f"thought-{uuid.uuid4().hex}", self._me, look.ts, burst, True)
        self._thoughts.append(thought)
        self._state.record_thought_needed(thought.thought_id, place.id)
        self._dynamics.record_wake(thought.ts, woke=True)
        row = {"thought": thought.thought_id, "burst": burst}
        try:
            given = self._describe(place, look, arrived, who, writes, conversation)
            self._uses.append({
                "op": "asked", **row, "ts": thought.ts, "thing": place.id, "look": look.seq, "arrived": sorted(shown),
                "conversation": None if conversation is None else conversation.id,
                "present": sorted(audience_at_hand(self._me, conversation)),
                "system": given.system, "description": given.description, "actions": given.actions})
            raw = self._model(given.system, given.description, given.actions)
        except Exception as exc:  # noqa: BLE001 - it is logged
            self._uses.append({"op": "failed", **row, "error": f"{type(exc).__name__}: {exc}"})
            traceback.print_exception(exc)
            return
        answer, actions = read_answer(raw, given.offered), []
        rejection = answer.rejection
        try:
            actions = [WayAction(a.object_id, a.action, a.arguments, a.references) for a in answer.actions]
        except ValueError as exc:  # arguments the records have no form for
            rejection = Rejection(REJECTED_ARGUMENTS, str(exc))
        self._uses.append({"op": "answered", **row, "raw": raw, "accepted": [asdict(a) for a in actions],
                           "rejection": None if rejection is None else asdict(rejection)})
        for action in actions:
            self._perform(burst, action)
            self._state.record_thought_touched(thought.thought_id, action.object_id)

    def _describe(self, place: Shown, look: WorldEvent, arrived: Sequence[WorldEvent], who: Mapping[str, str | None],
                  writes: Sequence[WorldWrite], conversation: Conversation | None) -> ModelInput:
        """What 7.6 puts in front of the model, and nothing else. What of it appears is the front's to say."""
        near = [Shown(n.node_id, n.state_summary.get("view") or {}, self._topology.vis_of(n.node_id))
                for n in self._topology.expose_neighbors(place.id, t=look.ts, vis_filter=self._me)]
        return build_model_input(
            self._identity, place,
            arrived=[Arrival(ev, who[ev.event_id]) for ev in arrived],
            neighbours=near,
            own_writes=writes,
            conversation=conversation,
            actions=[a for thing in (place.id, *(n.id for n in near)) if thing in self._objects
                     for a in self._actions_of(thing)])

    def _replay(self, way: Way, burst: str, look: WorldEvent) -> None:
        row = {"op": "replayed", "burst": burst, "way": way.thought_id, "ts": look.ts, "thing": look.source_id}
        self._replays.append(row)
        self._unsettled[burst] = row
        for action in way.actions:
            self._perform(burst, action)

    def _perform(self, burst: str, action: WayAction) -> None:
        """Ask one action of its object. One the object refuses by raising leaves no receipt, so the refusal is
        recorded for the agent: every action has a result it can read."""
        error, ok = "", False
        try:
            ok = self._substrate.invoke_object(self._me, action.object_id, action.action, action.args,
                                               caused_by=_wake(burst), target_ids=action.target_ids).ok
        except Exception as exc:  # noqa: BLE001 - what an object refuses is a result, whatever it raises
            error = str(exc) or type(exc).__name__
            self._substrate.emit_event(WorldEvent(
                seq=0, ts=self._substrate.now(), kind="object.invoked", actor_id=self._me, source_id=action.object_id,
                action=action.action, outcome_key=REFUSED, vis=(self._me,), caused_by=_wake(burst),
                payload={"ok": False, "args": action.args, "error": error}))
        self._bursts.append({"op": "did", "burst": burst, "object": action.object_id, "action": action.action,
                             "arguments": action.args, "references": list(action.target_ids), "ok": ok,
                             "refused": error})
        if not error:
            self._did.setdefault(burst, []).append(action)

    # -- what it keeps ------------------------------------------------------------------------

    def _load_kept(self) -> None:
        if self._kept_path.exists():
            kept = json.loads(atomic_read_text(self._kept_path))
            if kept["schema"] != SCHEMA or kept["agent"] != self._me:
                raise ValueError(f"{self._kept_path} is not what the driver of {self._me!r} kept")
            self._withheld = kept["withheld"]

    def _withhold(self, thing: str, seqs: list[int]) -> None:
        if self._withheld.get(thing, []) != seqs:
            self._withheld = {**self._withheld, thing: seqs}
            atomic_write(self._kept_path, json.dumps({"schema": SCHEMA, "agent": self._me, "withheld": self._withheld}) + "\n")

    def _take_up(self) -> None:
        """Read what the last run left, and tell the drive what a stop kept from reaching it."""
        thing_of: dict[str, str] = {}
        touched: dict[str, list[str]] = {}
        for row in self._bursts.rows():
            burst = row["burst"]
            if row["op"] == "looked":
                thing_of[burst] = row["thing"]
                if row["situation"] is not None:
                    self._situations[burst] = Situation(**row["situation"])
                if row["look"] > (self._state.history(row["thing"]).last_look or 0):
                    self._state.record_look(row["thing"], position=row["look"])
            elif row["op"] == "did":
                touched.setdefault(burst, []).append(row["object"])
                if not row["refused"]:
                    self._did.setdefault(burst, []).append(
                        WayAction(row["object"], row["action"], row["arguments"], row["references"]))
        for thought in self._thoughts.thoughts():
            self._state.record_thought_needed(thought.thought_id, thing_of[thought.burst])
            for thing in touched.get(thought.burst, ()):
                self._state.record_thought_touched(thought.thought_id, thing)
        self._tell_states()
        for row in self._replays.rows():
            if row["op"] == "replayed":
                self._unsettled[row["burst"]] = row
            else:
                self._unsettled.pop(row["burst"], None)


def _private_place(ev: WorldEvent) -> str:
    """The conversation a record was written into that not everyone can see; ``""`` when there is none."""
    return "" if EVERYONE in ev.vis else (declared_write(ev) or ((), ""))[1]


def _wake(burst: str) -> dict[str, str]:
    return {"kind": "wake", "ref_id": burst}


def make_driver(*, agent_id: str, name: str, self_description: str, substrate: SharedSubstrate, topology: Any, field: Any,
                objects: Mapping[str, WorldObject], dynamics: Any, model: ModelFunction, state_dir: Path | str,
                clock: Callable[[], float]) -> CoreDriver:
    """The driver `core_life.DRIVER_FACTORY` names."""
    return CoreDriver(agent_id=agent_id, name=name, self_description=self_description, substrate=substrate,
                      topology=topology, field=field, objects=objects, dynamics=dynamics, model=model,
                      state_dir=state_dir, clock=clock)


__all__ = ["CoreDriver", "make_driver"]
