"""What an agent had in files of its identity before its world had it: what was said, what the owner wrote about themself, and its memory.

The files are only read, and nothing is written beside them. What is in them comes into the world once: what was said by an external event
for the chat (`LifeChat.bring_over`), and the rest with the Agent when it begins (`harness_agent.agent.initial`).

- `sessions/chats.db`, table `records`: what happened in each conversation, by (chat, seq), each record as JSON with its `event`, `time` and
  fields. Before that a conversation had `sessions/<chat>/events.jsonl`, one record a line. The database took these in when it was opened, but
  for those it had, and noted the size and the time of the file; so a file it did not take in counts where it has no record.
- In the conversation `main`, "user" is what the owner said, by whatever way, and "reply" what the agent did. In one whose `meta.json` has a
  `place` and as `thing` "private:" and an account of that platform, an "event" is a message of that account if its `kind` ends with `.message`, as
  every platform names it, and one the agent sent if it ends with `.sent`; and "reply" is what the agent said there. All the
  other records are of what the agent did, and no messages.
- `memory/*.md`: one entry each, with fields as JSON between two lines `---` and then the text. One that says it is only proposed is
  none. One that is private stays where it is: a record of the memory cannot be that.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from harness_agent.app import NOT_SENT, SENT, participant_name
from harness_agent.app.attachments import as_now
from harness_agent.app.chat import MESSAGE, RECEIVED
from harness_agent.app.exchange import event_key
from harness_agent.world.blocks import text_of
from harness_agent.memory.state import persona_text, read
from harness_agent.places.chats import MAIN
from harness_agent.runtime.who import AGENT_ITSELF, PERSON
from harness_agent.runtime.who import PLATFORM

# CHOICE, REPLACEABLE: seconds between two notes of one message, of which one was made when it was said and the other when it was handed on.
# Two that are farther apart are two messages with the same text.
NOTED_WITHIN = 60.0

# Fields of a message of the owner that the message in the world has too.
_BESIDES = ("source_moment_id", "burst_id", "burst_index", "uris", "source_ref", "reply_to")


# The memory.


def records(directory: Path, warn: Any) -> list[dict[str, Any]]:
    """What is in the memory of an agent and what its owner wrote about themself, each `{"text", "time"}`, by the time. `warn(text)` is told of
    an entry that cannot be read."""
    found = []
    if about := persona_text(directory / "USER.md"):
        found.append({"text": f"About the owner:\n{about}", "time": (directory / "USER.md").stat().st_mtime})
    for file in sorted((directory / "memory").glob("*.md")):
        try:
            entry, time = _entry(file.read_text(encoding="utf-8", errors="replace")), file.stat().st_mtime
        except OSError as error:
            entry = None
            warn(f"the entry {file.name} of the memory cannot be read: {error}")
        if entry is not None and entry.get("status") != "proposed" and not _is_private(entry):
            found.append({"text": _told(entry), "time": next((float(entry[name]) for name in ("recorded_at", "updated") if _is_time(entry.get(name))), time)})
    return sorted(found, key=lambda one: one["time"])


def _is_time(value: Any) -> bool:
    return type(value) in (int, float) and value > 0


def _entry(text: str) -> dict[str, Any] | None:
    """The fields of an entry, with its `text`. None if it is none."""
    head, ends, rest = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not ends:
        return None
    entry: dict[str, Any] = {}
    for line in head.splitlines():
        name, _, value = line.partition(":")
        try:
            entry[name.strip()] = json.loads(value)
        except ValueError:
            entry[name.strip()] = value.strip()
    return entry | {"text": rest.strip()} if isinstance(entry.get("key"), str) else None


def _is_private(entry: dict[str, Any]) -> bool:
    return str(entry.get("visibility")).strip().lower() == "private" or bool(entry.get("sealed_payload"))


def _told(entry: dict[str, Any]) -> str:
    """All that an entry says: what it is about, for what alone it holds, and the text."""
    of = [f"{name} {entry[name]}" for name in ("place", "chat") if entry.get(name)]
    return "\n".join([entry["key"] + (f" ({', '.join(of)})" if of else "") + ":", *(str(part) for part in (entry.get("outline"), entry["text"]) if part)])


# What was said.


def conversations(directory: Path) -> list[dict[str, Any]]:
    """The conversation with the owner, and the private one with each account of a connected platform, if something was said there:
    `{"participant", "messages", "also"}`. The messages are as the chat of the world keeps them, in the order they were said. `also` has the
    accounts of the owner on the platforms, from which something in the first one was said."""
    sessions, private = directory / "sessions", []
    for file in sorted(sessions.glob("*/meta.json")):
        meta = read(file, None, recover=True)
        place, thing = (meta.get("place"), meta.get("thing")) if isinstance(meta, dict) else (None, None)
        if isinstance(place, str) and place and place != PLATFORM and isinstance(thing, str) and thing.startswith("private:") and thing != "private:":
            private.append((file.parent.name, {"platform": place, "account": thing.removeprefix("private:")}))
    with _database(sessions / "chats.db") as database:
        main, also = _with_the_owner(_rows(sessions, MAIN, database))
        found, replies, sent = [{"participant": PERSON, "messages": main, "also": also}], [one for one in main if one["by"] == AGENT_ITSELF], []
        for chat, who in private:
            messages, handed_on = _with_an_account(who, _rows(sessions, chat, database))
            found.append({"participant": who, "messages": messages, "also": []})
            replies += [one for one in messages if one["by"] == AGENT_ITSELF]
            sent.append((messages, handed_on))
    for messages, handed_on in sent:  # a platform also says what it sent, and mostly that is a reply there is already
        messages += [one for one, known in zip(handed_on, matched(handed_on, replies)) if known is None]
        messages.sort(key=lambda one: one["time"])
    return [one for one in found if one["messages"]]


def matched(said: list[dict[str, Any]], noted: list[dict[str, Any]]) -> list[int | None]:
    """For each message, which of those `noted` elsewhere is the same one, by its number there: it says the same, it is likewise of the Agent
    or of somebody else, and it was noted at about the same time. None is the same as two."""
    ahead: dict[Any, list[tuple[float, int]]] = defaultdict(list)
    for number, one in enumerate(noted):
        ahead[_what(one)].append((one["time"], number))
    for times in ahead.values():
        times.sort()
    found: list[int | None] = [None] * len(said)
    for place in sorted(range(len(said)), key=lambda number: said[number]["time"]):
        times, time = ahead.get(_what(said[place]), []), said[place]["time"]
        first = bisect_left(times, (time - NOTED_WITHIN, -1))
        if first < len(times) and times[first][0] <= time + NOTED_WITHIN:
            found[place] = times.pop(first)[1]
    return found


def _what(message: dict[str, Any]) -> tuple[bool, str]:
    return message["by"] == AGENT_ITSELF, text_of(message["content"])


@contextmanager
def _database(file: Path) -> Iterator[sqlite3.Connection | None]:
    """The database, if there is one. SQLite writes beside one that it opens, unless it is told that nobody changes it; then it does not see what is
    only in the log beside it. If there is something in that, a copy is read."""
    log = file.with_name(f"{file.name}-wal")
    if not file.is_file():
        yield None
    elif not log.is_file() or not log.stat().st_size:
        with closing(sqlite3.connect(f"{file.resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as database:
            yield database
    else:
        with tempfile.TemporaryDirectory(prefix="harness-chats-", ignore_cleanup_errors=True) as folder:
            for one in (file, log):
                shutil.copyfile(one, Path(folder) / one.name)
            with closing(sqlite3.connect(Path(folder) / file.name)) as database:
                yield database


def _rows(sessions: Path, chat: str, database: sqlite3.Connection | None) -> Iterator[dict[str, Any]]:
    """The records of a conversation that have to do with what was said, in their order. Each has a time: one that has none was made after the one
    before it."""
    file, rows = sessions / chat / "events.jsonl", {}
    taken = None if database is None else database.execute("SELECT size, mtime_ns FROM migrated_legacy WHERE chat = ?", (chat,)).fetchone()
    if file.is_file() and taken != (file.stat().st_size, file.stat().st_mtime_ns):
        with file.open("rb") as lines:
            for number, line in enumerate(lines, 1):
                if (row := _row(line)) is not None:
                    seq = row.get("seq")
                    rows.setdefault(seq if type(seq) is int else number, row)
    if database is not None:
        rows |= {seq: row for seq, payload in database.execute(
            "SELECT seq, payload FROM records WHERE chat = ? AND event IN ('user', 'reply', 'event', 'action', 'outcome')", (chat,))
            if (row := _row(payload)) is not None}
    last = 0.0
    for seq in sorted(rows):
        last = rows[seq]["time"] if _is_time(rows[seq].get("time")) else last
        yield rows[seq] | {"time": last}


def _row(text: str | bytes) -> dict[str, Any] | None:
    try:
        row = json.loads(text)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _with_the_owner(rows: Iterator[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    found, also = [], {}
    for row in rows:
        kind, data = row.get("event"), row.get("data")
        if kind == "event" and isinstance(data, dict) and data.get("owner") and isinstance(row.get("place"), str) \
                and str(data.get("chat")).startswith("private:"):
            who = {"platform": row["place"], "account": data["chat"].removeprefix("private:")}
            if all(who.values()):
                also[participant_name(who)] = who
        elif kind == "reply" and row.get("text"):
            found.append(_reply(row, row["text"]))
        elif kind == "user" and row.get("from_owner") is not False:  # else it was another conversation of the agent that said it
            files = [{name: one.get(name) for name in ("id", "name", "type", "size")} for one in row.get("files") or () if isinstance(one, dict)]
            if row.get("text") or files:
                content = {"text": str(row.get("text") or "")} | {name: row[name] for name in _BESIDES if row.get(name) is not None}
                found.append({"by": PERSON, "content": as_now(content | {"files": files}), "time": row["time"], "state": RECEIVED})
    return found, list(also.values())


def _with_an_account(who: dict[str, str], rows: Iterator[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The messages, and those that the platform said the agent sent."""
    found, handed_on, asked = [], [], None
    for row in rows:
        kind, data = row.get("event"), row.get("data") if isinstance(row.get("data"), dict) else {}
        if kind == "reply" and row.get("text"):
            found.append(_reply(row, row["text"]))
        elif kind == "event" and data.get("chat") == f"private:{who['account']}" and isinstance(text := data.get("text"), str):
            if str(row.get("kind")).endswith(".sent"):
                handed_on += [_reply(row, text)] if text else []
            elif str(row.get("kind")).endswith(".message") and not row.get("own") and isinstance(id := data.get("message"), str) and id:
                entry = {"type": row.get("kind"), "source": row.get("source"), "data": data | ({"text": None} if text else {})}
                found.append({"by": who, "content": as_now({"text": text, "entry": entry}), "time": row["time"], "state": RECEIVED,
                              "event": event_key({"kind": MESSAGE, "participant": who, "id": id})})
        elif kind == "action":  # after a reply: it is handed to the platform
            text = (row.get("args") or {}).get("text") if isinstance(row.get("args"), dict) else None
            asked = next((one for one in reversed(found) if one["by"] == AGENT_ITSELF and text_of(one["content"]) == text), None) if text else None
            verb = row.get("verb")
        elif kind == "outcome" and asked is not None and row.get("verb") == verb:
            if row.get("end") not in (None, "done"):
                asked |= {"state": NOT_SENT, "reason": ": ".join(str(part) for part in (row["end"], row.get("reason")) if part)}
            asked = None
    return found, handed_on


def _reply(row: dict[str, Any], text: Any) -> dict[str, Any]:
    return {"by": AGENT_ITSELF, "content": as_now({"text": str(text)}), "time": row["time"], "state": SENT}
