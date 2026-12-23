#!/usr/bin/env python3
"""Check the five hard rules of Ghost Bot v2 (WHITEPAPER-ghost-bot-v2.md 8.4) on what a service has recorded.

    python tools/ghost_v2_check.py <data dir>

`<data dir>` is the data folder of a service (the one that holds `core/`). Only the raw logs in it are read:
the world's records, what each agent's driver kept, the calls of the model and the limits they were under.
For each rule it prints `pass` or `fail`, how much was looked at, and every offending line. The exit code
is 1 when a rule fails.

1. Every action of an agent has a cause that leads back to one of its evaluations.
2. No action leads back to a timer, and every evaluation was set off by a new record or by the price of a
   use of the model coming down.
3. No system text and no action description that was put in front of the model tells the agent how to
   behave. The check knows phrasings, not meanings (`model_front.refuse_behaviour_instructions`).
4. Nothing put in front of the model came from a record that the agent, or somebody present, could not see:
   every record named as shown is judged again, and the words, names and ids of every other record are
   looked for in the text itself.
5. On every day the uses of the model and what they cost stayed within the limits in force.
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
    WorldEvent,
    can_see,
    declared_write,
    who_did,
    written_texts,
)
from harness_agent.runtime.model_front import (  # noqa: E402
    EVERYONE,
    BehaviourInstructionError,
    Conversation,
    DeclaredAction,
    audience_at_hand,
    record_appears,
    refuse_behaviour_instructions,
)

RULES = (
    "every action has a cause that leads back to an evaluation",
    "nothing was set off by a timer",
    "no behaviour instruction in front of the model",
    "nothing from a record the agent or those present could not see",
    "the uses of the model stayed within the limits",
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
    bursts: list[dict[str, Any]]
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
            home.name, rows(kept / "bursts.jsonl"), rows(kept / "uses.jsonl"), rows(kept / "replays.jsonl"),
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
    bad, seen = [], 0
    for logged in logs.agents:
        went = {row["burst"]: row for row in logged.bursts if row["op"] == "went"}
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
                bad.append(f"{_named(ev)}: its cause {cause['kind']} {cause['ref_id']!r} is no evaluation of {logged.agent}")
            else:
                evaluation = evaluations.get(went[cause["ref_id"]]["evaluation"])
                if evaluation is None or evaluation["decision"] != "go":
                    bad.append(f"{_named(ev)}: burst {cause['ref_id']} names no evaluation that decided to go")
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
                elif not row["price"] < last["table"][0]["want"]:
                    bad.append(f"{name}: set off by the price, which was {row['price']} and had not come down below "
                               f"{last['table'][0]['want']}")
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
    """What would give a record away if it stood in a text."""
    wrote, wrote_in = declared_write(ev) or ((), "")
    whole = [text for _, text in written_texts(ev)] + [name for name in (*wrote, wrote_in) if name]
    whole += [text for text in _strings(ev.payload) if len(text) >= TELLING_CHARS]
    return {line.strip()[:PROBE_CHARS] for text in whole for line in text.splitlines() if line.strip()}


def _stands_in(piece: str, text: str) -> bool:
    return piece in text and re.search(
        (r"(?<!\w)" if piece[0].isalnum() else "") + re.escape(piece)
        + (r"(?!\w)" if piece[-1].isalnum() and len(piece) < PROBE_CHARS else ""), text) is not None


def _conversation(logs: Logs, agent: str, conversation: str | None, before: int) -> Conversation | None:
    """The conversation it was in and who can see it, from the last record written into it."""
    if conversation is None:
        return None
    there = []
    for ev in logs.events:
        wrote, wrote_in = declared_write(ev) or ((), "")
        if ev.seq < before and can_see(agent, ev) and conversation in (wrote_in, *wrote):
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
            for ev in kept_out:
                for piece in sorted(telling[ev.seq]):
                    if _stands_in(piece, row["description"]) and piece not in pool:
                        bad.append(f"{name}: {piece!r} stands in front of it, from {_named(ev)}, which only "
                                   f"{sorted(ev.vis)} can see")
    return Verdict(f"{seen} uses of the model", bad)


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).date().isoformat()


def check_limits(logs: Logs) -> Verdict:
    bad, seen = [], 0
    for logged in logs.agents:
        uses = [row for row in logged.uses if row["op"] == "asked"]
        calls = [row for row in logs.calls if row["agent"] == logged.agent]
        seen += len(uses)
        if len(calls) > len(uses):
            bad.append(f"{logged.agent}: {len(calls)} calls of the model were made and {len(uses)} uses recorded")

        def in_force(ts: float, limits: list[dict[str, Any]] = logged.limits) -> dict[str, Any]:
            known = [row for row in limits if row["ts"] <= ts]
            return known[-1] if known else {"daily_calls": 0, "daily_budget": 0.0, "reserve": 0.0}

        made: dict[str, int] = {}
        for row in uses:
            day, limit = _day(row["ts"]), int(in_force(row["ts"])["daily_calls"])
            made[day] = made.get(day, 0) + 1
            if limit and made[day] > limit:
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
