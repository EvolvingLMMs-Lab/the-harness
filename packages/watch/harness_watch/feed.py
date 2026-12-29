"""A service watched by polling, as an Agent Space Protocol space: the part the watch spaces share.

A source (overleaf.py, huggingface.py, wandb.py) knows one service: how to sign in the way its own
tool does, and what is new there since the last poll. This module makes it a channel of an agent
identity: it polls, keeps what it has told in the account's file (`seen`), emits each new thing as
an event in its own chat, says whether it should wake the model by the account's `wake` policy,
and tells `<namespace>.online` when the service answers or stops answering.

What a source sees the first time (a project, a repository, a run) is its starting point: it is
recorded and never told, so connecting an account does not replay the past.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Protocol

from agent_space.space import Refused, Space, SqliteStore
from agent_space.util import now

RETRY_MAX = 3600.0
RECENT = 30


class WatchError(Exception):
    """The service could not be read: `code` is watch.missing (not signed in, no tool, nothing to
    watch), watch.failed (it answered with an error) or watch.unreachable (no answer)."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


@dataclass
class Item:
    """One new thing. `key` makes it unique, `chat` is where it is told, `text` the line the agent
    reads; `important` is what the source's narrower wake policy wakes for."""

    key: str
    chat: str
    group: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    important: bool = True


class Source(Protocol):
    namespace: str          # "overleaf"
    event: str              # "overleaf.changed"
    event_line: str
    item_line: str
    login_text: str         # how to sign in, said by <namespace>.login while it is not
    wakes: tuple[str, ...]  # the account's wake policies: "all", "off" and at most one narrower one
    poll: float
    problem: str | None     # set by take() when some of what it watches failed but the poll went on

    def take(self, seen: dict[str, Any]) -> list[Item]:
        """One poll, blocking: what is new since `seen`, which it updates; WatchError if it fails."""


def chat_of(prefix: str, name: str) -> str:
    """A chat named after a project or repository: the life names a place's chat after it, and such
    names take letters, digits, _ and - only, 64 at most."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or "unnamed"
    if len(slug) > 40:
        slug = f"{slug[:32]}-{hashlib.sha1(name.encode()).hexdigest()[:7]}"
    return f"{prefix}:{slug}"


def message_id(namespace: str, key: str) -> str:
    """A thing's id: msg: as the life expects of what a turn started by others may act on."""
    return f"msg:{namespace}-{hashlib.sha1(key.encode()).hexdigest()[:16]}"


class Settings:
    """The account's file: identity, the fields it was connected with, and `seen`, what the source
    has told (its own shape)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else {}
        self.seen: dict[str, Any] = self.data.get("seen") or {}

    def get(self, name: str, default=None):
        return self.data.get(name, default)

    def folder(self, name: str) -> Path | None:
        """A folder of the account's own next to its file (`<file>.<name>`), or None without a file."""
        return self.path.with_name(f"{self.path.stem}.{name}") if self.path else None

    def save(self) -> None:
        if not self.path:
            return
        current = json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
        current["seen"] = self.seen
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)


class WatchSpace:
    def __init__(self, source: Source, *, settings: Settings, wake: str | None = None, poll: float | None = None,
                 data: Path | None = None, owner_identity: str | None = None):
        wake = wake or source.wakes[0]
        if wake not in source.wakes:
            raise ValueError(f"wake is one of {source.wakes}, not {wake!r}")
        self.source, self.settings, self.wake = source, settings, wake
        self.poll = source.poll if poll is None else poll
        self.owner_identity = owner_identity
        self.online = False
        self.reason: str | None = None
        self.things: dict[str, dict[str, Any]] = {}
        self.order: deque[str] = deque(maxlen=RECENT * 10)
        self._closing = False
        ns = source.namespace
        store = SqliteStore(str(data / "record.db")) if data else None
        vocabulary = {
            "namespaces": {ns: {"version": "0.1.0", "line": source.event_line}},
            "types": {f"{ns}.account": {"line": "The account, and whether the service answers."},
                      f"{ns}.item": {"line": source.item_line}},
            "verbs": {f"{ns}.login": {"line": "Whether it is signed in, or how to sign it in.", "effect": "read",
                                      "default": {"end": "done"}, "stale": "allow"}},
            "events": {source.event: {"line": source.event_line, "perceived": "all"},
                       f"{ns}.online": {"line": "The service answers, or does not (`online`, `reason`).",
                                        "perceived": "all"}},
            "forms": {"text": {"media": "text/plain", "line": "The recent events, one per line."}},
        }
        self.space = Space(
            capabilities={
                "state": "external", "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "owner": {"line": "The account's owner, through the host.", "verbs": ["*"], "consent": True},
                        "member": {"line": "The agent: reads.", "verbs": [f"{ns}.login"]},
                        "guest": {"line": "Reads only.", "verbs": []},
                    },
                    "default_role": "member", "outside": True, "grace_seconds": 300},
                "forms": ["text"],
            },
            vocabulary=vocabulary, store=store, keep_seconds=90 * 86400 if store else None,
            hello={"inspector.profile": {"role": "member", "owner": "owner"}},
        )
        h = self.space.handlers
        h.observe = self._observe
        h.admit = self._admit
        h.verbs[f"{ns}.login"] = self._login

    # -- The space --------------------------------------------------------------------------

    def _admit(self, request):
        if request["role"] == "owner" and self.owner_identity and request.get("participant") != self.owner_identity:
            raise Refused("forbidden", "only the identity this account belongs to may take the owner role")
        return request["role"]

    def _observe(self, ctx):
        account = {"id": "account", "type": f"{self.source.namespace}.account", "online": self.online,
                   **({"reason": self.reason} if self.reason else {}), "confirmed": now()}
        recent = [self.things[t] for t in list(self.order)[-RECENT:] if t in self.things]
        out: dict[str, Any] = {"structure": {"things": [account, *recent]}, "confirmed": account["confirmed"]}
        if "text" in ctx.forms:
            lines = [t["text"] for t in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(nothing yet)"}}
        return out

    async def _login(self, ctx):
        if self.online:
            return {"result": {"text": "It is signed in and the service answers."}}
        return {"result": {"text": self.reason or self.source.login_text}}

    # -- Polling --------------------------------------------------------------------------

    def _set_online(self, online: bool, reason: str | None = None) -> None:
        if online != self.online or reason != self.reason:
            self.online, self.reason = online, reason
            self.space.emit(f"{self.source.namespace}.online", {"online": online, **({"reason": reason} if reason else {})},
                            things=["account"], source="outside")

    def _take(self) -> list[Item]:
        items = self.source.take(self.settings.seen)
        self.settings.save()
        return items

    def _record(self, item: Item) -> None:
        ns = self.source.namespace
        thing = {"id": message_id(ns, item.key), "type": f"{ns}.item", "chat": item.chat, "text": item.text,
                 **item.data, "time": now()}
        self.things[thing["id"]] = thing
        self.order.append(thing["id"])
        while len(self.things) > self.order.maxlen:
            self.things.pop(next(iter(self.things)))
        addressed = self.wake == "all" or (self.wake != "off" and item.important)
        self.space.emit(self.source.event,
                        {**item.data, "chat": item.chat, "text": item.text, "message": thing["id"],
                         "group_name": item.group, "addressed": addressed, "named": False, "owner": False},
                        things=[thing["id"]], source="outside")

    async def poll_once(self) -> bool:
        """One poll; whether it worked."""
        try:
            items = await asyncio.to_thread(self._take)
        except WatchError as error:
            self._set_online(False, f"{error.code}: {error}")
            return False
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            self._set_online(False, f"{type(error).__name__}: {error}")
            return False
        self._set_online(True, getattr(self.source, "problem", None))
        for item in items:
            self._record(item)
        return True

    async def run(self) -> None:
        wait = self.poll
        while not self._closing:
            wait = self.poll if await self.poll_once() else min(max(wait, self.poll, 1.0) * 2, RETRY_MAX)
            await asyncio.sleep(wait)

    async def serve(self, listen: str, ready=None) -> None:
        task = asyncio.get_running_loop().create_task(self.run())
        listener = await self.space.listen(listen)
        if ready:
            ready(listener.address)
        try:
            await self.space.wait_closed()
        finally:
            self._closing = True
            task.cancel()


def serve_main(make_source, prog: str, description: str, argv=None, extra=None) -> int:
    """The entry of a watch space: `make_source(args, settings)` builds its source; `extra(parser)`
    adds the source's own arguments."""
    import argparse  # noqa: PLC0415

    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("--wake", help="which events are addressed to the agent")
    parser.add_argument("--poll", type=float, help="seconds between polls")
    parser.add_argument("--config", help="the account's settings and what it has told (JSON)")
    parser.add_argument("--data", help="a folder for the record (in memory without)")
    parser.add_argument("--listen", default="ws://127.0.0.1:0")
    parser.add_argument("--owner", help="the identity (ed25519:...) that may take the owner role")
    if extra:
        extra(parser)
    args = parser.parse_args(argv)
    data = Path(args.data) if args.data else None
    if data:
        data.mkdir(parents=True, exist_ok=True)
    settings = Settings(Path(args.config) if args.config else None)
    space = WatchSpace(make_source(args, settings), settings=settings, wake=args.wake, poll=args.poll, data=data,
                       owner_identity=args.owner)

    def ready(address):
        if address != "stdio":
            print(json.dumps({"space": address}), flush=True)

    asyncio.run(space.serve(args.listen, ready))
    return 0
