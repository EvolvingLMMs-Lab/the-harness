#!/usr/bin/env python3
"""Check the five hard rules of Ghost Bot v2 (WHITEPAPER-ghost-bot-v2.md 8.4) on what a service has recorded.

    python tools/ghost_v2_check.py <data dir>

`<data dir>` is the data folder of a service (the one that holds `core/`). Only the raw logs in it are read:
the world's records, what each agent's driver kept, the calls of the model and the limits they were under.
For each rule it prints `pass` or `fail`, how much was looked at, and every offending line. The exit code
is 1 when a rule fails.

1. Every action has somebody who did it and, when it is an agent, a cause that leads back to its look after one
   of its evaluations.
2. No action leads back to a timer, and every evaluation was set off by a new record, by the price of a use of
   the model coming down, or by the quota having changed (a new day, another limit).
3. No system text and no action description that was put in front of the model tells the agent how to
   behave. The check knows phrasings, not meanings (`model_front.refuse_behaviour_instructions`).
4. Nothing put in front of the model came from a record that may not appear there. The rule is the front's
   (`model_front.record_appears`), applied again to every record there was, for every input that was logged:
   each record named as shown has to pass it, and the ids and the words of each that does not pass are looked
   for in the text itself.
5. Every use of the model was logged with what was put in front of it, was made under a finite daily limit of
   calls, and stayed within that limit and the budget of its day.

What it cannot see: an instruction in words it has no pattern for, or in the description of a place (words of
others stand there); content that was reworded, shortened to a part of a line, or that an agent repeated in
words of its own elsewhere (its notebook, a public post, one that was refused); an id inside a longer string
(a link that holds the id of a conversation); an object that says a private thing is public; what an object no
longer holds; a clock that was set forward and back, after which the world's time waits for the real one to
catch up; a record that a clock or a program made and that carries the mark of an outside arrival; anything that
was done without a record, or by somebody who can write the logs themselves (a command run in a Terminal can
write wherever the user account can).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _part in ("src", "packages/agent"):
    if str(ROOT / _part) not in sys.path:
        sys.path.insert(0, str(ROOT / _part))

from harness_agent.places.world_substrate import (  # noqa: E402
    BOOKKEEPING_KINDS,
    LOOKED,
    WorldEvent,
    can_see,
    declared_place,
    declared_write,
    who_did,
    written_texts,
)
from harness_agent.runtime.model_front import (  # noqa: E402
    BehaviourInstructionError,
    Conversation,
    DeclaredAction,
    audience_at_hand,
    ids_of,
    record_appears,
    refuse_behaviour_instructions,
)

RULES = (
    "every action has a doer, and an agent's a cause that leads back to an evaluation",
    "nothing was set off by a timer",
    "no behaviour instruction in front of the model",
    "nothing in front of the model from a record that may not appear there",
    "every use of the model logged, and within a finite limit",
)
# In a record's payload, strings shorter than this are names of kinds, parties and states, which many records
# share. What was written and the names of conversations are looked for whatever their length.
TELLING_CHARS = 12
# How much of a line is looked for: objects show only the beginning of a long text.
PROBE_CHARS = 60


def rows(path: Path) -> list[dict[str, Any]]:
    """The complete lines of a log; none when it is not there."""
    if not path.is_file():
        return []
    whole, _, _ = path.read_bytes().rpartition(b"\n")
    return [json.loads(line) for line in whole.split(b"\n") if line]


@dataclass
class AgentLogs:
    """What the driver of one agent kept."""

    agent: str
    uses: list[dict[str, Any]]
    replays: list[dict[str, Any]]
    evaluations: list[dict[str, Any]]
    thoughts: list[dict[str, Any]]
    settlements: list[dict[str, Any]]
    limits: list[dict[str, Any]]


@dataclass
class Logs:
    events: list[WorldEvent]
    agents: list[AgentLogs]
    calls: list[dict[str, Any]]
    who: dict[str, str | None] = field(init=False)
    by_id: dict[str, WorldEvent] = field(init=False)
    by_seq: dict[int, WorldEvent] = field(init=False)

    def __post_init__(self) -> None:
        self.who = who_did(self.events)
        self.by_id = {ev.event_id: ev for ev in self.events}
        self.by_seq = {ev.seq: ev for ev in self.events}


def read_logs(data: Path) -> Logs:
    core = data / "core"
    if not (core / "world" / "events.jsonl").is_file():
        raise SystemExit(f"no records of a v2 world in {data} (no core/world/events.jsonl)")
    agents = []
    for home in sorted(p for p in (core / "agents").glob("*") if p.is_dir()):
        kept = home / "driver"
        agents.append(AgentLogs(
            home.name, rows(kept / "uses.jsonl"), rows(kept / "replays.jsonl"),
            rows(kept / "drive-evaluations.jsonl"), rows(kept / "thoughts.jsonl"), rows(kept / "settlements.jsonl"),
            rows(home / "limits.jsonl")))
    events = [WorldEvent.from_dict(row) for row in rows(core / "world" / "events.jsonl")]
    return Logs(sorted(events, key=lambda ev: ev.seq), agents, rows(core / "model" / "calls.jsonl"))


@dataclass
class Verdict:
    looked_at: str
    offending: list[str]


def _named(ev: WorldEvent) -> str:
    return f"record {ev.seq} ({ev.actor_id or 'nobody'}: {ev.action_kind} at {ev.source_id})"


def check_causes(logs: Logs) -> Verdict:
    # An action nobody is named for is nobody's: whose it was cannot be told, nor what it came from.
    unnamed = [ev for ev in logs.events if ev.kind == "object.invoked" and not ev.actor_id]
    bad, seen = [f"{_named(ev)}: it does not say who did it" for ev in unnamed], len(unnamed)
    for logged in logs.agents:
        went = {ev.caused_by["ref_id"]: ev.payload.get("evaluation") for ev in logs.events
                if ev.kind == LOOKED and ev.actor_id == logged.agent and ev.caused_by is not None}
        evaluations = {row["number"]: row for row in logged.evaluations}
        for ev in (ev for ev in logs.events if ev.actor_id == logged.agent):
            seen += 1
            at = ev
            while at.caused_by is not None and at.caused_by["kind"] == "event":
                before = logs.by_id.get(at.caused_by["ref_id"])
                if before is None or before.seq >= at.seq or before.actor_id != logged.agent:
                    break
                at = before
            cause = at.caused_by
            if cause is None:
                bad.append(f"{_named(ev)}: no cause")
            elif cause["kind"] != "wake" or cause["ref_id"] not in went:
                bad.append(f"{_named(ev)}: its cause {cause['kind']} {cause['ref_id']!r} is no look of {logged.agent}")
            else:
                evaluation = evaluations.get(went[cause["ref_id"]])
                if evaluation is None or evaluation["decision"] != "go":
                    bad.append(f"{_named(ev)}: the look it comes from names no evaluation that decided to go")
        bursts_of: dict[Any, list[str]] = {}
        for burst, number in went.items():
            bursts_of.setdefault(number, []).append(burst)
        bad += [f"evaluation {number} of {logged.agent}: it went {len(bursts)} times" for number, bursts in bursts_of.items()
                if len(bursts) > 1]
    return Verdict(f"{seen} records of what agents did", bad)


def check_no_timer(logs: Logs) -> Verdict:
    bad, seen = [], 0
    own = {logged.agent for logged in logs.agents}
    for ev in (ev for ev in logs.events if logs.who[ev.event_id] in own):
        at: WorldEvent | None = ev
        while at is not None and at.caused_by is not None:
            if at.caused_by["kind"] == "timer":
                bad.append(f"{_named(ev)}: leads back to the timer {at.caused_by['ref_id']!r}")
                break
            before = logs.by_id.get(at.caused_by["ref_id"]) if at.caused_by["kind"] == "event" else None
            at = before if before is not None and before.seq < at.seq else None
    for logged in logs.agents:
        decided, last = 0, None
        for row in logged.evaluations:
            seen += 1
            name, trigger = f"evaluation {row['number']} of {logged.agent}", row["trigger"]
            if trigger["kind"] == "record":
                record = logs.by_seq.get(trigger["position"])
                if record is None or not can_see(logged.agent, record):
                    bad.append(f"{name}: set off by record {trigger['position']}, which {logged.agent} cannot have seen")
                elif record.seq <= decided:
                    bad.append(f"{name}: set off by record {record.seq}, which is not new: {decided} was decided on before")
                decided = max(decided, trigger["position"])
            elif trigger["kind"] == "price":
                if last is None or last["decision"] != "nothing" or not last["table"]:
                    bad.append(f"{name}: set off by the price, and nothing was waiting for it to come down")
                elif row["now"] < trigger["moment"]:
                    bad.append(f"{name}: set off by a moment that had not come: {trigger['moment']}, at {row['now']}")
                elif row["price"] is None or not row["price"] < last["table"][0]["want"]:
                    bad.append(f"{name}: set off by the price, which was {row['price']} and had not come down below "
                               f"{last['table'][0]['want']}")
            elif trigger["kind"] == "quota":
                if last is None or last["quota"] == row["quota"]:
                    bad.append(f"{name}: set off by a change of the quota, which had not changed")
            else:
                bad.append(f"{name}: set off by {trigger['kind']!r}")
            last = row
    return Verdict(f"{seen} evaluations", bad)


def check_no_instruction(logs: Logs) -> Verdict:
    bad, seen = [], 0
    for logged in logs.agents:
        for row in (row for row in logged.uses if row["op"] == "asked"):
            seen += 1
            actions = [DeclaredAction(a["object"], a["action"], a["description"], a["parameters"])
                       for a in json.loads(row["actions"])]
            try:
                refuse_behaviour_instructions(row["system"], actions)
            except BehaviourInstructionError as found:
                bad.append(f"{row['thought']} of {logged.agent}: {found}")
    return Verdict(f"{seen} uses of the model", bad)


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for part in value.values():
            yield from _strings(part)
    elif isinstance(value, (list, tuple)):
        for part in value:
            yield from _strings(part)


def _telling(ev: WorldEvent) -> set[str]:
    """The words that would give a record away if they stood in a text."""
    whole = [text for _, text in written_texts(ev)]
    whole += [text for text in _strings(ev.payload) if len(text) >= TELLING_CHARS and text != ev.action]
    return {line.strip()[:PROBE_CHARS] for text in whole for line in text.splitlines() if line.strip()}


def _stands_in(piece: str, text: str) -> bool:
    return piece in text and re.search(
        (r"(?<!\w)" if piece[0].isalnum() else "") + re.escape(piece)
        + (r"(?!\w)" if piece[-1].isalnum() and len(piece) < PROBE_CHARS else ""), text) is not None


def _id_stands_in(name: str, text: str) -> bool:
    """Whether an id stands in a text as a whole, not as a piece of a longer one."""
    return name in text and re.search(rf"(?<![\w:/-]){re.escape(name)}(?![\w/-]|[:.]\w)", text) is not None


def _conversation(logs: Logs, agent: str, conversation: str | None, before: int) -> Conversation | None:
    """The conversation it was in and who can see it, from the last record written into it."""
    if conversation is None:
        return None
    there = []
    for ev in logs.events:
        wrote = declared_write(ev)
        if ev.seq < before and can_see(agent, ev) and wrote is not None and conversation in (declared_place(ev), *wrote[0]):
            there.append(ev)
    return Conversation(conversation, there[-1].vis if there else (agent,), ())


def check_nothing_unseen(logs: Logs) -> Verdict:
    bad, seen = [], 0
    telling = {ev.seq: _telling(ev) for ev in logs.events}
    everything = {ev.seq: "\n".join((ev.event_id, ev.source_id, *ev.target_ids, *ev.uris, *_strings(ev.payload)))
                  for ev in logs.events}
    for logged in logs.agents:
        me = logged.agent
        for row in (row for row in logged.uses if row["op"] == "asked"):
            seen += 1
            name = f"{row['thought']} of {me}"
            conversation = _conversation(logs, me, row["conversation"], row["look"])
            present = audience_at_hand(me, conversation)
            if present != set(row["present"]):
                bad.append(f"{name}: present were {sorted(present)}, and it took {row['present']} to be")
            allowed, kept_out = [], []
            for ev in (ev for ev in logs.events if ev.seq < row["look"]):
                # That an object was put in the world is the host's record: it is about no party.
                who = None if ev.kind in BOOKKEEPING_KINDS else logs.who[ev.event_id]
                fits = can_see(me, ev) and record_appears(ev, who, me, row["thing"], conversation)
                (allowed if fits else kept_out).append(ev)
            fitting = {ev.seq for ev in allowed}
            for seq in row["arrived"]:
                if seq not in fitting:
                    bad.append(f"{name}: record {seq} was shown to it, and it or somebody of {sorted(present)} could not see that")
            pool = "\n".join(everything[ev.seq] for ev in allowed)
            # An id a record that appears left or stands in may be named; one it only refers to may not.
            named = {i for ev in allowed for i in ids_of(ev)} | {row["thing"], row["conversation"]}
            text = "\n".join((row["system"], row["description"], row["actions"]))
            for ev in kept_out:
                for piece in sorted(telling[ev.seq]):
                    if _stands_in(piece, text) and piece not in pool:
                        bad.append(f"{name}: {piece!r} stands in front of it, from {_named(ev)}, which only "
                                   f"{sorted(ev.vis)} can see")
                for i in sorted(ids_of(ev) - named):
                    if _id_stands_in(i, text):
                        bad.append(f"{name}: the id {i!r} stands in front of it, of {_named(ev)}, which may not appear there")
    return Verdict(f"{seen} uses of the model", bad)


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).date().isoformat()


def check_limits(logs: Logs) -> Verdict:
    bad, seen = [], 0
    for logged in logs.agents:
        uses = [row for row in logged.uses if row["op"] in ("asked", "failed")]
        uses = list({row["thought"]: row for row in reversed(uses)}.values())[::-1]  # each use once
        asked = {row["thought"] for row in logged.uses if row["op"] == "asked"}
        failed = {row["thought"] for row in logged.uses if row["op"] == "failed"}
        for thought in logged.thoughts:
            if thought["thought_id"] not in asked | failed:
                bad.append(f"{thought['thought_id']} of {logged.agent}: nothing says what was put in front of the model")
        bad += [f"{row['thought']} of {logged.agent}: it was answered, and nothing says what was asked"
                for row in logged.uses if row["op"] == "answered" and row["thought"] not in asked]
        calls = [row for row in logs.calls if row["agent"] == logged.agent]
        seen += len(uses)
        if len(calls) > len(uses):
            bad.append(f"{logged.agent}: {len(calls)} calls of the model were made and {len(uses)} uses recorded")

        def in_force(ts: float, limits: list[dict[str, Any]] = logged.limits) -> dict[str, Any]:
            known = [row for row in limits if row["ts"] <= ts]
            return known[-1] if known else {"daily_calls": None, "daily_budget": 0.0, "reserve": 0.0}

        made: dict[str, int] = {}
        for row in uses:
            day, limit = _day(row["ts"]), in_force(row["ts"])["daily_calls"]
            made[day] = made.get(day, 0) + 1
            if not limit:
                bad.append(f"{row['thought']} of {logged.agent}: "
                           + ("no limit is on record for it" if limit is None else "it was made with a daily limit of 0"))
            elif made[day] > limit:
                bad.append(f"{row['thought']} of {logged.agent}: use {made[day]} on {day}, and the limit was {limit}")
        spent: dict[str, float] = {}
        for row in calls:
            day, limits = _day(row["time"]), in_force(row["time"])
            spent[day] = spent.get(day, 0.0) + float(row["cost_usd"] or 0.0)
            budget = float(limits["daily_budget"])
            if budget > 0 and spent[day] > budget - float(limits["reserve"]):
                bad.append(f"call at {row['time']} of {logged.agent}: ${spent[day]:.4f} spent on {day}, and the limit was "
                           f"${budget - float(limits['reserve']):.4f}")
    return Verdict(f"{seen} uses of the model", bad)


CHECKS = (check_causes, check_no_timer, check_no_instruction, check_nothing_unseen, check_limits)


def check(data: Path) -> list[Verdict]:
    logs = read_logs(data)
    return [one(logs) for one in CHECKS]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data", type=Path, help="the data folder of a service")
    verdicts = check(parser.parse_args(argv).data)
    for number, (rule, verdict) in enumerate(zip(RULES, verdicts), 1):
        print(f"{number}. {'fail' if verdict.offending else 'pass'}  {rule} ({verdict.looked_at})")
        for line in verdict.offending:
            print(f"     {line}")
    return int(any(verdict.offending for verdict in verdicts))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
