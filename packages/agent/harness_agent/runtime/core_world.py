"""The one world the identities on the new core (`agent.core = "v2"`) of a session host live in.

`SharedWorld` holds a `SharedSubstrate`, an `EventTopologyGraph`, an `ObjectiveBroadcastField` and the
objects, and is made when the first such identity starts. Everybody in it reads the same topology and
the same field.

* **The App is one object for all.** Its state is the people's: moments, rooms, who said what to whom.
  `WorldApp` keeps each conversation in the store the desktop shows it from.
* **The Terminal, the Browser and the notebook are one object per identity**, `terminal:<id>`, `browser:<id>`
  and `notebook:<id>`, seen by that identity alone. Each resolves files in one personal space, its
  identity's, and what arrives at a browser from a subscription is visible to everyone who can see that browser.

Everything the world keeps for itself is under the directory it is given (`core/` in the host's data
folder): `world/` the records, the kernel, the last topology and field; `objects/` each object's own
state; `agents/<id>/` what a driver keeps; `model/` the model calls. `refuse_writable` refuses to go on
when any of it, or a store the App writes, is inside a directory an agent can write.

The topology and the field are functions of the records: they are built again from them at every start.
The files kept of them are for reading, and nothing loads them.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.sdk import file_lock
from harness_agent.places.app_object import AppWorldObject, _chats_storage_id
from harness_agent.places.browser_object import BrowserWorldObject
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.moments import MomentsStore, default_moments_root
from harness_agent.places.notebook_object import NotebookWorldObject
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_substrate import (
    BOOKKEEPING_KINDS,
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObject,
    WorldObjectSpec,
    WorldReceipt,
    declared_place,
    write_follow_up_counts,
)

OWNER = "owner"
MAIN = "main"
EVERYONE = "*"


class WritableSystemFiles(RuntimeError):
    """A file the system keeps would be inside a directory an agent can write."""


def refuse_writable(system: Iterable[Path], writable: Iterable[Path]) -> None:
    """Raise `WritableSystemFiles` when a system directory and a writable one are, or hold, one another."""
    roots = [Path(os.path.realpath(root)) for root in writable]
    for path in system:
        real = Path(os.path.realpath(path))
        for root in roots:
            if real.is_relative_to(root) or root.is_relative_to(real):
                raise WritableSystemFiles(f"the new core does not start: {real}, which the system keeps for "
                                          f"itself, overlaps {root}, which an agent can write")


def owner_chat(agent_id: str, chat: str = MAIN) -> str:
    """The world's name for the conversation `chat` between the owner and an agent. Every agent has a
    conversation called `main`; here each has a name of its own."""
    return f"dm:{OWNER}:{agent_id}" + ("" if chat == MAIN else f":{chat}")


class _ChatStores:
    """The chat stores of the identities in the world behind the one interface the App object writes to."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._of: dict[str, Any] = {}  # agent -> its Chats
        self._chat: dict[str, tuple[Any, str]] = {}  # the App's storage id -> the store and the chat in it
        self._held: dict[str, tuple[Any, int, frozenset[str]]] = {}  # conversation -> its store, at which version, what it has

    def join(self, agent_id: str, chats: Any) -> None:
        with self._lock:
            self._of[agent_id] = chats
            self._chat = {k: v for k, v in self._chat.items() if v[0] is not chats}

    def leave(self, agent_id: str) -> None:
        with self._lock:
            chats = self._of.pop(agent_id, None)
            self._chat = {k: v for k, v in self._chat.items() if v[0] is not chats}

    def agents(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._of)

    def held(self, chat_id: str) -> frozenset[str] | None:
        """The ids of the messages a `dm:` conversation has now; none when it is not there any more, and
        `None` while the store it is kept in is not here and nobody can tell."""
        parts = chat_id.split(":")[1:]
        if (parts[1] if parts[0] == OWNER else parts[0]) not in self.agents():
            return None
        try:
            chats, chat = self.locate(chat_id)
        except ValueError:
            return frozenset()
        version = chats.version
        with self._lock:
            known = self._held.get(chat_id)
        if known is None or known[0] is not chats or known[1] != version:
            ids = frozenset(str(r["id"]) for r in chats.read(chat, limit=None) if r.get("id")) \
                if chat in chats.ids() else frozenset()
            known = (chats, version, ids)
            with self._lock:
                self._held[chat_id] = known
        return known[2]

    def locate(self, chat_id: str) -> tuple[Any, str]:
        """The store and the chat that keep a `dm:` conversation. One between two agents is kept once, in
        the store of the first of them (by id) that is here."""
        parts = chat_id.split(":")[1:]
        with self._lock:
            if parts[0] == OWNER:
                chats, chat = self._of[parts[1]], parts[2] if len(parts) > 2 else MAIN
                if chat not in chats.ids():
                    raise ValueError(f"no conversation {chat!r} with the owner")
            else:
                chats, chat = next(self._of[p] for p in parts if p in self._of), _chats_storage_id(chat_id)
            self._chat[_chats_storage_id(chat_id)] = (chats, chat)
            return chats, chat

    def _found(self, storage_id: str) -> tuple[Any, str]:
        with self._lock:
            found = self._chat.get(storage_id)
        if found is None:
            raise ValueError(f"no conversation {storage_id!r}")
        return found

    def ensure(self, storage_id: str, *, kind: str, title: str) -> dict:
        chats, chat = self._found(storage_id)
        return chats.ensure(chat, kind=MAIN if chat == MAIN else kind, title=title)

    def record(self, storage_id: str, event: str, **data: Any) -> dict:
        chats, chat = self._found(storage_id)
        return chats.record(chat, event, **data)

    def read(self, storage_id: str, **options: Any) -> list:
        chats, chat = self._found(storage_id)
        return chats.read(chat, **options)

    def react(self, storage_id: str, reaction: str, **options: Any) -> dict:
        chats, chat = self._found(storage_id)
        return chats.react(chat, reaction, **options)


class WorldApp(AppWorldObject):
    """The App for several agents: every conversation has one name and is visible to its parties alone.

    An agent may call its own conversations with the owner by their name in its store (`main`); the
    records carry the world's name (`owner_chat`). The owner never acts on this object: whatever the owner
    does reaches the world from outside (`ingest_incoming_*`), so the records know one owner.
    """

    def __init__(self, *, substrate: SharedSubstrate, persist_dir: Path, moments: MomentsStore, commons: Any,
                 clock: Callable[[], float]) -> None:
        self._stores = _ChatStores()
        super().__init__(substrate=substrate, persist_dir=persist_dir, moments=moments, commons=commons,
                         chats=self._stores, clock=clock)

    def join(self, agent_id: str, chats: Any) -> None:
        with self._lock:
            self._stores.join(agent_id, chats)
            self._known_contacts.add(agent_id)

    def leave(self, agent_id: str) -> None:
        with self._lock:
            self._stores.leave(agent_id)

    def serves(self, agent_id: str) -> bool:
        """Whether this agent is in the world, so that what is said to it is an arrival here."""
        return agent_id in self._stores.agents()

    # -- names of conversations ----------------------------------------------------------

    def _parties(self, chat_id: str) -> list[str]:
        return chat_id.split(":")[1:3]

    def _conversation_for(self, actor_id: str, raw: Any, peer_id: Any = None) -> str:
        """The world's name of the conversation an agent means; `BoundaryViolationError` when it is not a party."""
        chat_id = str(raw or "").strip()
        if chat_id.startswith("chat:"):
            chat_id = chat_id[len("chat:"):]
        if chat_id.startswith("room:"):
            return chat_id
        if not chat_id:
            chat_id = self.dm_chat_id_for_contact(actor_id, str(peer_id or OWNER).strip())
        elif not chat_id.startswith("dm:"):
            chat_id = owner_chat(actor_id, chat_id)
        parts = chat_id.split(":")[1:]
        if parts[0] != OWNER:
            parts = sorted(parts)
            chat_id = ":".join(("dm", *parts))
        if actor_id not in parts[:2]:
            raise BoundaryViolationError(f"{actor_id!r} is not a party to {chat_id!r}")
        absent = [p for p in parts[:2] if p != OWNER and not self.serves(p)]
        if absent or len(set(parts[:2])) != 2 or (parts[0] != OWNER and len(parts) != 2):
            raise ValueError(f"no conversation {chat_id!r}: it is between two that are here")
        self._stores.locate(chat_id)
        return chat_id

    def dm_chat_id_for_contact(self, actor_id: str, contact_id: str) -> str:
        pair = [str(actor_id or "").strip() or OWNER, str(contact_id or "").strip() or OWNER]
        if OWNER in pair:
            pair.remove(OWNER)
            return owner_chat(pair[0])
        return ":".join(("dm", *sorted(pair)))

    def dm_node_for_contact(self, contact_id: str, *, chat_id: str | None = None) -> str:
        """The node of a conversation; without one, an agent's conversation with the owner, and for the
        owner, who has one with every agent, the owner's moments."""
        if chat_id and str(chat_id).strip():
            return f"chat:{str(chat_id).strip()}"
        contact = str(contact_id or OWNER).strip() or OWNER
        return f"moments:{OWNER}" if contact == OWNER else f"chat:{owner_chat(contact)}"

    def _resolve_participants(self, *, chat_id: str, actor_id: str, explicit: Iterable[str] | None = None,
                              peer_id: str | None = None) -> list[str]:
        if chat_id.startswith("room:"):
            return super()._resolve_participants(chat_id=chat_id, actor_id=actor_id)
        return self._parties(chat_id)

    # -- the object ----------------------------------------------------------------------

    def place_of(self, actor_id: str, action: str, args: Mapping[str, Any]) -> str | None:
        """See `AimsActions`: the conversation, or the moment, an action is about."""
        try:
            if action in ("send_burst", "send_message", "react"):
                chat_id = self._conversation_for(actor_id, args.get("chat_id"), args.get("peer_id"))
                return self._chat_place(chat_id) if not chat_id.startswith("room:") else self._room_place(actor_id, chat_id[5:])
            if action in ("like_moment", "comment_moment"):
                moment_id = str(args.get("moment_id") or "").strip()
                return moment_id if moment_id and self._moments.get_moment(moment_id) is not None else None
            if "room" in args:
                return self._room_place(actor_id, str(args["room"]))
        except (ValueError, KeyError, BoundaryViolationError):
            return None
        return ""

    def _room_place(self, actor_id: str, room: str) -> str | None:
        place = self._chat_place(f"room:{room}")
        there = {f"chat:room:{r['id']}" for r in self._commons.list_rooms(actor_id=actor_id) if r.get("can_read", True)}
        return place if place in there else None

    def gone(self, things: Iterable[tuple[str, str]]) -> set[str]:
        """See `Forgets`: messages cleared, rewound or deleted, and moments and comments deleted, in the stores
        that keep them."""
        moments: dict[str, set[str] | None] = {}  # moment -> what is under it, None when it is gone

        def under(moment_id: str) -> set[str] | None:
            if moment_id not in moments:
                found = self._moments.get_moment(moment_id)
                moments[moment_id] = None if found is None else {str(c.get("id")) for c in found.get("comments") or ()}
            return moments[moment_id]

        out = set()
        for thing, place in things:
            if thing.startswith(("room:", "chat:")):  # a room itself, not what is in it
                continue
            # A reaction is there as long as the message it is on.
            said = thing[len("reaction:"):].rsplit(":", 2)[0] if thing.startswith("reaction:") else thing
            if place.startswith("chat:room:"):
                there = self._commons is None or self._commons.get_message(said, room=place[len("chat:room:"):]) is not None
            elif place.startswith("chat:"):
                held = self._stores.held(place[len("chat:"):])
                there = held is None or str((self._messages_by_id.get(said) or {}).get("id") or said) in held
            elif place:
                comments = under(place)
                there = comments is not None and (thing in comments or thing.startswith("like:"))
            else:
                there = under(thing) is not None
            if not there:
                out.add(thing)
        return out

    def _forget(self) -> None:
        """Let go of the messages the stores have no more, so that nothing this object shows quotes them."""
        with self._lock:
            for chat_id, messages in self._messages_by_chat.items():
                held = self._stores.held(chat_id) if chat_id.startswith("dm:") else None
                if held is not None and any(m["id"] not in held for m in messages):
                    messages[:] = [m for m in messages if m["id"] in held]

    def read_chat_messages(self, chat_id: str = MAIN, **page: Any) -> list[dict[str, Any]]:
        self._forget()
        return super().read_chat_messages(chat_id, **page)

    def view(self, actor_id: str) -> dict[str, Any]:
        self._forget()
        seen = super().view(actor_id)
        for contact_id, contact in seen["contacts"].items():
            contact["channel_bounds"]["can_dm"] = contact_id == OWNER or self.serves(contact_id)
        return seen

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        if str(actor_id or "").strip() == OWNER:
            raise BoundaryViolationError("what the owner does reaches the world from outside, never as an action here")
        call = dict(args or {})
        if action in ("send_burst", "send_message", "react"):
            call["chat_id"] = self._conversation_for(actor_id, call.get("chat_id"), call.pop("peer_id", None))
            call.pop("participants", None)  # who is in a conversation is not the speaker's to say
        elif action == "open_dm":
            call["chat_id"] = owner_chat(actor_id)
        return super().invoke(actor_id, action, call)

    # -- arrivals ------------------------------------------------------------------------
    # Under the substrate's lock from the start: an action takes it before this object's, and so must these.

    def ingest_incoming_message(self, *, sender_id: str, text: str, chat_id: str = MAIN,
                                participants: Sequence[str] | None = None, message_id: str | None = None,
                                persist_chat: bool = True, **rest: Any) -> WorldEvent:
        with self._substrate.exclusive():
            if not chat_id.startswith(("room:", "dm:")):
                agents = [p for p in participants or () if p != OWNER]
                if len(agents) != 1:
                    raise ValueError(f"which agent's conversation {chat_id!r} is meant is not said")
                chat_id = self._conversation_for(agents[0], chat_id)
            if not persist_chat:
                self._keep_arrived(chat_id, sender_id, text, message_id)
            return super().ingest_incoming_message(sender_id=sender_id, text=text, chat_id=chat_id,
                                                   message_id=message_id, persist_chat=persist_chat, **rest)

    def _keep_arrived(self, chat_id: str, sender_id: str, text: str, message_id: str | None) -> None:
        """Keep a message its store holds already among the messages this object can show and answer to."""
        with self._lock:
            if chat_id.startswith("room:"):
                row = self._commons.get_message(message_id, room=self._room_slug(chat_id))
            else:
                chats, chat = self._stores.locate(chat_id)
                row = next((r for r in reversed(chats.read(chat)) if r.get("id") == message_id), None)
            if row is None:
                raise ValueError(f"message {message_id!r} is not in {chat_id!r}")
            kept = {"id": message_id, "message_id": message_id, "seq": int(row["seq"]), "ts": float(row["time"]),
                    "server_ts": float(row["time"]), "chat_id": chat_id, "sender_id": sender_id,
                    "participants": self._resolve_participants(chat_id=chat_id, actor_id=sender_id),
                    "text": str(text).strip()}
            self._messages_by_chat.setdefault(self._conversation(chat_id), []).append(kept)
            self._messages_by_id[message_id] = kept
            self._append_jsonl_unlocked(self._messages_log_path, kept)

    def ingest_incoming_moment(self, **arrival: Any) -> WorldEvent:
        with self._substrate.exclusive():
            return super().ingest_incoming_moment(**arrival)

    def ingest_incoming_moment_response(self, **arrival: Any) -> WorldEvent:
        with self._substrate.exclusive():
            return super().ingest_incoming_moment_response(**arrival)


@dataclass(frozen=True)
class Resident:
    """What one identity has in the world: the objects it can reach, by id, and where its driver keeps its state."""

    agent_id: str
    terminal: TerminalWorldObject
    browser: BrowserWorldObject
    notebook: NotebookWorldObject
    objects: Mapping[str, WorldObject]
    state_dir: Path


class SharedWorld:
    """See the module. `catch_up` and `refresh` are called by the lives; nothing here runs by itself."""

    def __init__(self, root: Path | str, *, commons: Any, moments_root: Path | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.root = Path(root)
        self.moments_root = Path(moments_root) if moments_root is not None else default_moments_root()
        self.commons = commons
        for directory in self._own_directories():
            directory.mkdir(parents=True, exist_ok=True)
        self._claim = file_lock(self.root / ".world.lock", blocking=False)  # one world, one process
        self._claim.__enter__()
        try:
            self._start(clock)
        except BaseException:
            self._claim.__exit__(None, None, None)
            raise

    def _start(self, clock: Callable[[], float]) -> None:
        # `space` is nobody's: every agent is given a space of its own when it joins.
        self.substrate = SharedSubstrate(self.root / "space", persist_dir=self.root / "world", clock=clock)
        self.topology = EventTopologyGraph(substrate=self.substrate, clock=clock)
        self.field = ObjectiveBroadcastField()
        self._lock = threading.Lock()  # of the records and what is built from them
        self._refreshing = threading.Lock()
        self._arrived: dict[int, WorldEvent] = {}  # recorded, not folded in yet, by seq
        self._records: list[WorldEvent] = []
        self._counted = 0
        self._samples: dict[str, int] = {}  # object -> observations in its closed windows
        self._node_vis: dict[str, frozenset[str]] = {}  # of who can see a record that is about the node
        self._place_vis: dict[str, frozenset[str]] = {}  # of who can see something written into it
        self._residents: dict[str, Resident] = {}
        self._listeners: list[Callable[[], None]] = []
        self._arrived.update((ev.seq, ev) for ev in self.substrate.events_since(0))
        # Before any object subscribes, so that a failing object never keeps a record from here.
        self._unsubscribe = self.substrate.subscribe(self._on_record)
        self.catch_up()
        if self._arrived:
            raise ValueError(f"the world's records lack number {self.last_seq + 1}")
        self.app = WorldApp(substrate=self.substrate, persist_dir=self.root / "objects" / "app",
                            moments=MomentsStore(self.moments_root, clock=clock), commons=self.commons, clock=clock)
        self.substrate.register_object(self.app)

    def _own_directories(self) -> tuple[Path, ...]:
        return tuple(self.root / name for name in ("world", "objects", "agents", "model"))

    # -- who is in it --------------------------------------------------------------------

    def join(self, identity: Any, chats: Any) -> Resident:
        """Put an identity in: a space, a terminal, a browser and a notebook of its own, and its conversations in
        the App."""
        agent_id = identity.id
        if agent_id == OWNER:
            raise ValueError("an identity called 'owner' cannot be told from the owner in the records")
        workspace = identity.workspace_dir()
        refuse_writable(
            (*self._own_directories(), self.moments_root, *([Path(self.commons.root)] if self.commons else ()),
             *(identity.directory / name for name in ("sessions", "usage", "tree"))),
            (workspace, self.substrate.personal_root, *self.substrate.mounted_roots))
        self.substrate.give_space(agent_id, workspace)
        kept = self.root / "objects"
        terminal = TerminalWorldObject(self.substrate, object_id=f"terminal:{agent_id}", vis=(agent_id,),
                                       state_path=kept / f"terminal-{agent_id}.json", space_of=agent_id)
        browser = BrowserWorldObject(self.substrate, object_id=f"browser:{agent_id}", vis=(agent_id,),
                                     state_path=kept / f"browser-{agent_id}.json",
                                     content_dir=kept / f"browser-{agent_id}-pages", space_of=agent_id)
        notebook = NotebookWorldObject(self.substrate, kept / f"notebook-{agent_id}", object_id=f"notebook:{agent_id}",
                                       vis=(agent_id,), space_of=agent_id)
        self.app.join(agent_id, chats)
        for obj in (terminal, browser, notebook):
            self.substrate.register_object(obj)
        state_dir = self.root / "agents" / agent_id
        state_dir.mkdir(parents=True, exist_ok=True)
        resident = Resident(agent_id, terminal, browser, notebook,
                            {o.spec().id: o for o in (self.app, terminal, browser, notebook)}, state_dir)
        self._residents[agent_id] = resident
        return resident

    def leave(self, agent_id: str) -> None:
        """Take an identity out. Its terminal stops what runs in it; what that left is in the records."""
        resident = self._residents.pop(agent_id, None)
        if resident is not None:
            resident.terminal.close()
            self.app.leave(agent_id)

    def residents(self) -> tuple[Resident, ...]:
        return tuple(self._residents.values())

    # -- the records, and what is read from them -------------------------------------------

    def listen(self, heard: Callable[[], None]) -> Callable[[], None]:
        """Call `heard()` after every new record, on the thread that made it. Returns how to stop."""
        self._listeners.append(heard)
        return lambda: self._listeners.remove(heard)

    def _on_record(self, ev: WorldEvent) -> None:
        # The substrate may be held by this thread. The topology is taken before the substrate by whoever
        # looks at neighbours, so the record is only put down here and folded in by `catch_up`.
        with self._lock:
            self._arrived[ev.seq] = ev
        for heard in list(self._listeners):
            heard()

    def catch_up(self) -> None:
        """Fold the records in, in their order. Never call it while holding the substrate."""
        with self._lock:
            while (ev := self._arrived.pop(len(self._records) + 1, None)) is not None:
                self._records.append(ev)
                self._fold(ev)

    def records_since(self, seq: int) -> list[WorldEvent]:
        """The records after `seq` that are folded in, in order."""
        with self._lock:
            return self._records[seq:]

    @property
    def last_seq(self) -> int:
        with self._lock:
            return len(self._records)

    def _fold(self, ev: WorldEvent) -> None:
        self.topology.ingest_event(ev)
        self._name_nodes(ev)
        if ev.kind in BOOKKEEPING_KINDS:  # the host set the object up; nothing changed at it
            if ev.kind == "object.registered":
                self.field.register_prior(WorldObjectSpec.from_dict(ev.payload["spec"]))
            return
        self.field.ingest_event(ev)
        self._close_window(ev.source_id)

    def _name_nodes(self, ev: WorldEvent) -> None:
        """Say who can see each thing the record names.

        A place where parties add content is as visible as what was written into it, whoever names it
        elsewhere: a public post does not show everyone the name of a private conversation. Any other
        thing is as visible as the most visible record that is about it. One that has only been linked to
        is visible to nobody but itself.
        """
        place = declared_place(ev)
        if place:
            self._place_vis[place] = self._place_vis.get(place, frozenset()) | frozenset(ev.vis)
        for node in ev.target_ids:
            self._node_vis[node] = self._node_vis.get(node, frozenset()) | frozenset(ev.vis)
        for node in {*ev.target_ids, *(n for link in ev.struct_links for n in link), *([place] if place else ())}:
            vis = self._place_vis.get(node) or self._node_vis.get(node) or frozenset({node})
            self.topology.ensure_node(node, vis=(EVERYONE,) if EVERYONE in vis else sorted(vis))

    def _close_window(self, object_id: str) -> None:
        """Close the object's observation window when it holds as much as all its windows before it.

        The design says the first two readings go window by window and not how long a window is. It is
        settled here, by the records alone, so that every reader and every restart get the same readings:
        one observation always reads as zero, whatever the object is, so a window has at least two of
        what it has any of; and no window outweighs more evidence than it holds.
        """
        actions, changes = self.field.window_sizes(object_id)
        if actions + changes >= max(2, self._samples.get(object_id, 0)) and 1 not in (actions, changes):
            self.field.update_calibration(object_id)
            self._samples[object_id] = self._samples.get(object_id, 0) + actions + changes

    def refresh(self, now: float) -> None:
        """Bring the readings to `now`: the records so far, what became of the writes, the spread."""
        self.catch_up()
        with self._refreshing:
            records = self.records_since(0)
            if self._counted != len(records):
                for object_id, (writes, followed) in write_follow_up_counts(records).items():
                    self.field.set_write_counts(object_id, writes, followed)
                self._counted = len(records)
            self.field.diffuse(self.topology, t=now)

    def close(self) -> None:
        for agent_id in list(self._residents):
            self.leave(agent_id)
        self._unsubscribe()
        self.catch_up()
        self.topology.save(self.root / "world" / "topology_state.json")
        self.field.save(self.root / "world" / "field_state.json")
        self._claim.__exit__(None, None, None)
