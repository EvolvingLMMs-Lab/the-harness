"""App external world object (Ghost Bot v2 Wave 2 Slice W2A).

Mounts the social & communication surface (multi-bubble ``send_burst``, bidirectional
``Moments``, single-room ``Commons`` ACLs & workspace bindings, ``set_presence``,
lightweight ``react``, and exogenous ``incoming_message`` / ``incoming_moment`` arrivals)
as an equal ``WorldObject`` (``kappa_ext=1, kappa_write=1``) on ``SharedSubstrate``.

Key contracts enforced (``wave2_contracts.md`` Frozen v1.5):
- Zero built-in periodic timers, polling loops, or ``time.sleep`` calls (§1.5).
- Strict split between active agent actions (``kind="object.invoked"``, non-empty ``actor_id``
  & ``action``) and exogenous arrivals (``kind="object.exogenous"``, ``actor_id=""``,
  ``action=""``, ``caused_by={"kind": "exogenous", "ref_id": ...}``) (§1.2, §2.1).
- Multi-bubble ``send_burst`` persists each bubble independently with server ``id``, ``ts``,
  ``burst_id``, ``burst_index``, ``chat_id``, ``participants``, ``source_moment_id``, and
  forwards caller ``target_ids``; emits 1 ``WorldEvent`` per bubble in ``events.jsonl`` (§2.1–2.2).
- Dedicated ``object.invoked`` events for ``set_presence`` and ``react`` (§2.1).
- Intrinsic ``struct_links`` between each contact's DM chat node and Moments node (§2.3).
- Fine-grained per-contact ``view(actor_id)`` and ``event_id``/``seq``-indexed receipts (§1.4, §2.5).
- An action that leaves something declares it in its receipt (``data["wrote"]``, and
  ``data["wrote_in"]`` when it sits in a conversation or under a moment): messages, a reaction that
  was not there yet, a moment, a new like, a comment, a room. An incoming message declares the same
  two fields. Reading, routing, room settings, removing or repeating a reaction or a like, and a
  presence line (nothing later can point at it) declare nothing left.
- A message, a moment or a comment declares the existing things it cites as used (``data["used"]``):
  the references and addresses the caller gave, the moment a message was sent from, a moment's
  media files, the comment a comment replies to. Liking, reacting, marking read and the other
  actions on a thing use nothing.
- Each record, and each block of ``view(actor_id)``, says who can see it. What belongs to a private
  conversation is visible to its participants: messages sent and arriving, reactions, and the records
  added alongside them. What belongs to a room is visible to its members as the room store lists them,
  or to everyone when the store lets everyone read the room. Moments and what is added under them, and
  presence, are visible to everyone. What an actor has read, and a route it looked up, only to it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from harness.sdk import atomic_write, file_lock
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.moments import ALLOWED_MEDIA_KINDS, MomentsStore
from harness_agent.places.world_substrate import (
    USED,
    WROTE,
    WROTE_IN,
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
)

APP_OBJECT_SCHEMA = "app-world-object-v2"
_log = logging.getLogger(__name__)
MAX_BURST_BUBBLES = 32
MAX_BUBBLE_CHARS = 4000
MAX_PACING_SECONDS = 30.0
DEFAULT_PACING_SECONDS = 0.6


def _text(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _texts(description: str) -> dict[str, Any]:
    return {"type": "array", "items": {"type": "string"}, "description": description}


def _parameters(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_MOMENT_ID = _text("Id of the moment.")
_ROOM = _text("Id or title of the room.")
_CHAT_ID = _text("Id of the conversation: main, dm:<id>:<id> or room:<room>; main when absent.")
_CITES = _texts("Ids or addresses of existing things it refers to.")
_URIS = _texts("Paths or addresses of files and pages shared with it.")
_SOURCE_REF = _text("Path or address of the file or page it is about.")
_SENDING = {
    "chat_id": _CHAT_ID,
    "pacing_s": {
        "type": ["number", "array"],
        "items": {"type": "number"},
        "description": f"Seconds noted before each message after the first, from 0 to {MAX_PACING_SECONDS:g}, or a list "
        f"with one number per message; {DEFAULT_PACING_SECONDS:g} when absent.",
    },
    "source_moment_id": _text("Id of the moment it was written from."),
    "source_ref": _SOURCE_REF,
    "uris": _URIS,
    "target_ids": _CITES,
}

# Every action ``invoke`` takes: what it leaves or reads, and its arguments. Not listed are other spellings
# ``invoke`` also takes for an argument, and what a host states about a message rather than an actor
# (``participants``, ``peer_id``, ``burst_id``, ``author_name``, the ``chat_id`` of a presence).
_ACTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "send_burst": (
        "Leaves several messages in a conversation, one after another.",
        _parameters(
            {
                "bubbles": _texts(
                    f"The text of each message, 1 to {MAX_BURST_BUBBLES} of them; a text is cut at {MAX_BUBBLE_CHARS} characters."
                ),
                **_SENDING,
            },
            "bubbles",
        ),
    ),
    "send_message": (
        "Leaves one message in a conversation.",
        _parameters({"text": _text(f"The text, cut at {MAX_BUBBLE_CHARS} characters."), **_SENDING}, "text"),
    ),
    "react": (
        "Leaves a short reaction on a message, or withdraws one.",
        _parameters(
            {
                "reaction": _text("The reaction, 1 to 16 characters."),
                "chat_id": _CHAT_ID,
                "target_message_id": _text("Id of the message; the latest one of the conversation when absent."),
                "target_seq": {"type": "integer", "description": "Number of the message in its conversation, in place of its id."},
                "active": {"type": "boolean", "description": "False withdraws the reaction, which some conversations refuse; true when absent."},
                "target_ids": _texts("Ids of other things the record refers to."),
            },
            "reaction",
        ),
    ),
    "set_presence": (
        "Leaves a status line next to the actor's name, visible to everyone, in place of the one before.",
        _parameters(
            {
                "presence_text": _text("The line, cut at 160 characters; an empty one removes it."),
                "target_ids": _texts("Ids of other things the record refers to."),
            }
        ),
    ),
    "publish_moment": (
        "Leaves a moment, a post visible to everyone, made of at least one of text, media and source_ref.",
        _parameters(
            {
                "text": _text("The text of the moment."),
                "media": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string", "enum": sorted(ALLOWED_MEDIA_KINDS), "description": "What it is; link when absent."},
                            "uri": _text("Path, address, or base64 data URL of an image."),
                            "title": _text("Its title."),
                            "mime": _text("Its media type."),
                        },
                        "required": ["uri"],
                        "additionalProperties": False,
                    },
                    "description": "Pictures, files and links shown in the moment.",
                },
                "source_ref": _SOURCE_REF,
                "uris": _URIS,
                "target_ids": _CITES,
            }
        ),
    ),
    "like_moment": (
        "Leaves a like on a moment, or removes it.",
        _parameters(
            {
                "moment_id": _MOMENT_ID,
                "liked": {"type": "boolean", "description": "False removes the like; true when absent."},
                "target_ids": _texts("Ids of other things the record refers to."),
            },
            "moment_id",
        ),
    ),
    "comment_moment": (
        "Leaves a comment under a moment, visible to everyone.",
        _parameters(
            {
                "moment_id": _MOMENT_ID,
                "text": _text("The text of the comment."),
                "reply_to_id": _text("Id of the comment it replies to."),
                "target_ids": _CITES,
            },
            "moment_id",
            "text",
        ),
    ),
    "mark_moments_read": (
        "Marks moments as read by the actor.",
        _parameters({"moment_ids": _texts("Ids of the moments.")}, "moment_ids"),
    ),
    "open_dm": (
        "Reads which conversation is the direct one with the author of a moment, and leaves nothing in it.",
        _parameters(
            {"moment_id": _MOMENT_ID, "chat_id": _text("Id returned when one of the two is the owner; main when absent.")},
            "moment_id",
        ),
    ),
    "create_room": (
        "Creates a room, or sets the members and workspace given for one that is already there.",
        _parameters(
            {
                "room": _text("Id of the room."),
                "title": _text("Its title; made from the id when absent."),
                "members": _texts("Ids of those who can read and write in it; everyone when absent."),
                "workspace": _text("Id of the workspace bound to it."),
            },
            "room",
        ),
    ),
    "room_info": ("Reads the title, members and workspace of a room.", _parameters({"room": _ROOM}, "room")),
    "add_room_member": (
        "Adds a member to a room; a room open to everyone becomes one with listed members.",
        _parameters({"room": _ROOM, "member_id": _text("Id of who is added.")}, "room", "member_id"),
    ),
    "remove_room_member": (
        "Removes a member from a room with listed members.",
        _parameters({"room": _ROOM, "member_id": _text("Id of who is removed.")}, "room", "member_id"),
    ),
    "set_room_workspace": (
        "Binds a workspace to a room, or unbinds the one it has.",
        _parameters(
            {"room": _ROOM, "workspace": {"type": ["string", "null"], "description": "Id of the workspace; null unbinds it."}},
            "room",
            "workspace",
        ),
    ),
}
DECLARED_ACTIONS: tuple[str, ...] = tuple(_ACTIONS)


def _canonical_hash(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _chats_storage_id(chat_id: str) -> str:
    """Map logical chat IDs (such as ``dm:astra:carbon``) to valid ``Chats`` session directory IDs."""
    cleaned = "".join(
        ch if (ch.isascii() and (ch.isalnum() or ch in "_-")) else "-"
        for ch in str(chat_id or "main")
    ).strip("-")
    return cleaned[:64] or "main"


def _clean_str_list(values: Iterable[Any] | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        s = values.strip()
        return [s] if s else []
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str):
            raise TypeError("identifier list entries must be strings")
        s = raw.strip()
        if not s:
            continue
        if "\x00" in s:
            raise ValueError("identifier list entries must not contain NUL bytes")
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _cited(*tokens: str | None) -> dict[str, list[str]]:
    """The ``used`` declaration for the existing things a message, moment or comment cites; empty for none."""
    cited = _clean_str_list([t for t in tokens if t])
    return {USED: cited} if cited else {}


def _require_no_nul(name: str, value: str) -> str:
    if "\x00" in value:
        raise ValueError(f"{name} must not contain NUL bytes")
    return value


def _looks_like_uri(token: str) -> bool:
    return "://" in token or token.startswith(("file:", "/"))


def _looks_like_uri_or_path_token(token: str) -> bool:
    return "://" in token or "/" in token or "\\" in token or token.startswith("file:")


def _collect_shared_uri_args(args: Mapping[str, Any]) -> list[str]:
    merged: list[str] = []
    for key in ("uris", "artifact_uris", "shared_uris"):
        for item in _clean_str_list(args.get(key)):
            if item not in merged:
                merged.append(item)
    return merged


def _has_local_shared_artifact(
    uris: Sequence[str] = (),
    source_ref: Any = None,
    media: Any = None,
) -> bool:
    for u in uris:
        if isinstance(u, str) and u.strip().lower().startswith("file://"):
            return True
    if isinstance(source_ref, str) and source_ref.strip().lower().startswith("file://"):
        return True
    if isinstance(source_ref, Mapping) and str(source_ref.get("uri") or "").strip().lower().startswith("file://"):
        return True
    if isinstance(media, Iterable) and not isinstance(media, str | bytes | Mapping):
        for item in media:
            if isinstance(item, Mapping) and str(item.get("uri") or "").strip().lower().startswith("file://"):
                return True
    return False


_LOGICAL_ID_PREFIXES: tuple[str, ...] = (
    "chat:",
    "room:",
    "dm:",
    "moments:",
    "mom-",
    "cmt-",
    "seq:",
    "ev-",
    "msg-",
    "wake-",
    "burst-",
    "in-",
)


def _normalize_pacing(raw: Any, bubble_count: int) -> list[float]:
    if raw is None:
        return [0.0 if i == 0 else DEFAULT_PACING_SECONDS for i in range(bubble_count)]
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        val = float(raw)
        if not math.isfinite(val) or val < 0.0 or val > MAX_PACING_SECONDS:
            raise ValueError(f"pacing_s must be finite and within [0, {MAX_PACING_SECONDS}]")
        return [0.0 if i == 0 else round(val, 4) for i in range(bubble_count)]
    if isinstance(raw, Sequence) and not isinstance(raw, str | bytes):
        vals: list[float] = []
        for item in raw:
            if isinstance(item, bool) or not isinstance(item, int | float):
                raise TypeError("pacing_s sequence entries must be numbers")
            v = float(item)
            if not math.isfinite(v) or v < 0.0 or v > MAX_PACING_SECONDS:
                raise ValueError(f"pacing_s entries must be within [0, {MAX_PACING_SECONDS}]")
            vals.append(round(v, 4))
        if not vals:
            return [0.0 if i == 0 else DEFAULT_PACING_SECONDS for i in range(bubble_count)]
        if len(vals) < bubble_count:
            pad = vals[-1]
            vals.extend(pad for _ in range(bubble_count - len(vals)))
        return vals[:bubble_count]
    raise TypeError("pacing_s must be a number or sequence of numbers")


class AppWorldObject:
    """Equal external ``WorldObject`` wrapping App DM/group chats, Moments, and presence."""

    SCHEMA = APP_OBJECT_SCHEMA

    def __init__(
        self,
        *,
        object_id: str = "app",
        substrate: SharedSubstrate | None = None,
        persist_dir: Path | str | None = None,
        moments: MomentsStore | None = None,
        commons: CommonsSpace | None = None,
        chats: Any | None = None,
        primary_agent_id: str | None = None,
        clock: Callable[[], float] = time.time,
        vis: Sequence[str] = ("*",),
    ) -> None:
        oid = str(object_id or "").strip()
        if not oid or oid == "*":
            raise ValueError("object_id must be a non-empty non-wildcard string")
        self._object_id = oid
        self._clock = clock
        self._vis = tuple(str(v).strip() for v in vis if str(v).strip()) or ("*",)
        self._lock = threading.RLock()

        base_dir: Path | None = None
        if persist_dir is not None:
            base_dir = Path(persist_dir)
            base_dir.mkdir(parents=True, exist_ok=True)
        elif substrate is not None and substrate.persist_dir is not None:
            base_dir = substrate.persist_dir / f"app_{oid}"
            base_dir.mkdir(parents=True, exist_ok=True)
        self._persist_dir = base_dir

        if moments is not None:
            self._moments = moments
        elif base_dir is not None:
            self._moments = MomentsStore(base_dir / "moments", clock=clock)
        else:
            raise ValueError("AppWorldObject requires either moments or persist_dir/substrate.persist_dir")

        if commons is not None:
            self._commons: CommonsSpace | None = commons
        elif base_dir is not None:
            self._commons = CommonsSpace(base_dir / "commons", clock=clock)
        else:
            self._commons = None

        self._chats = chats
        inferred_agent = primary_agent_id
        if not inferred_agent and chats is not None:
            inferred_agent = getattr(getattr(chats, "identity", None), "id", None)
        self._primary_agent_id: str = str(inferred_agent or "").strip()

        self._state_path: Path | None = (base_dir / "app_state.json") if base_dir is not None else None
        self._messages_log_path: Path | None = (
            (base_dir / "app_messages.jsonl") if base_dir is not None else None
        )
        self._receipts_log_path: Path | None = (
            (base_dir / "app_receipts.jsonl") if base_dir is not None else None
        )

        self._chat_seqs: dict[str, int] = {}
        self._messages_by_chat: dict[str, list[dict[str, Any]]] = {}
        self._messages_by_id: dict[str, dict[str, Any]] = {}
        self._reactions_by_msg: dict[str, list[dict[str, Any]]] = {}
        self._presence_by_actor: dict[str, dict[str, Any]] = {}
        self._unread_by_actor_chat: dict[str, dict[str, int]] = {}
        # Who everyone can know of, and who else each actor knows from conversations not everyone can see.
        self._known_contacts: set[str] = {"owner"}
        self._contacts_by_actor: dict[str, set[str]] = {}
        if self._primary_agent_id:
            self._known_contacts.add(self._primary_agent_id)
        self._last_exo_state_key: str = "exo:init"

        self._receipts_by_event_id: dict[str, dict[str, Any]] = {}
        self._receipts_by_seq: dict[int, dict[str, Any]] = {}
        self._emitting_companion = False
        self._substrate: SharedSubstrate | None = None
        self._unsubscribe: Callable[[], None] | None = None

        self._load_persisted_state()
        if substrate is not None:
            self.bind_substrate(substrate)

    @property
    def id(self) -> str:
        return self._object_id

    @property
    def moments(self) -> MomentsStore:
        return self._moments

    @property
    def commons(self) -> CommonsSpace | None:
        return self._commons

    def _now(self) -> float:
        return round(float(self._clock()), 3)

    def bind_substrate(self, substrate: SharedSubstrate) -> None:
        """Attach ``SharedSubstrate`` to emit exogenous events, per-bubble companions, and receipts."""
        with self._lock:
            if self._substrate is substrate:
                return
            if self._unsubscribe is not None:
                try:
                    self._unsubscribe()
                except Exception as exc:  # noqa: BLE001 - external subscriber cleanup
                    _log.debug("AppWorldObject unsubscribe error: %s", exc)
                self._unsubscribe = None
            self._substrate = substrate
            self._unsubscribe = substrate.subscribe(self._on_substrate_event)

    # -- persistence --------------------------------------------------------------------

    def _load_persisted_state(self) -> None:
        if self._state_path is not None and self._state_path.is_file():
            try:
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for cid, seq_v in (raw.get("chat_seqs") or {}).items():
                        if isinstance(seq_v, int) and seq_v > 0:
                            self._chat_seqs[str(cid)] = seq_v
                    for aid, pres in (raw.get("presence_by_actor") or {}).items():
                        if isinstance(pres, dict):
                            self._presence_by_actor[str(aid)] = dict(pres)
                    for aid, umap in (raw.get("unread_by_actor_chat") or {}).items():
                        if isinstance(umap, dict):
                            self._unread_by_actor_chat[str(aid)] = {
                                str(k): max(0, int(v)) for k, v in umap.items() if int(v) > 0
                            }
                    for cid in raw.get("known_contacts") or ():
                        if isinstance(cid, str) and cid.strip():
                            self._known_contacts.add(cid.strip())
                    for aid, cids in (raw.get("contacts_by_actor") or {}).items():
                        self._contacts_by_actor[str(aid)] = {str(cid) for cid in cids}
                    exo_key = raw.get("last_exo_state_key")
                    if isinstance(exo_key, str) and exo_key.strip():
                        self._last_exo_state_key = exo_key.strip()
                    for mid, rlist in (raw.get("reactions_by_msg") or {}).items():
                        if isinstance(rlist, list):
                            self._reactions_by_msg[str(mid)] = [
                                dict(r) for r in rlist if isinstance(r, dict)
                            ]
            except (OSError, ValueError) as exc:
                _log.debug("Ignoring unreadable persisted AppWorldObject file: %s", exc)

        if self._messages_log_path is not None and self._messages_log_path.is_file():
            try:
                for line in self._messages_log_path.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if not isinstance(row, dict) or not row.get("id") or not row.get("chat_id"):
                        continue
                    chat_id = self._conversation(str(row["chat_id"]))
                    mid = str(row["id"])
                    self._messages_by_chat.setdefault(chat_id, []).append(row)
                    self._messages_by_id[mid] = row
                    seq_val = row.get("seq")
                    if isinstance(seq_val, int) and seq_val > self._chat_seqs.get(chat_id, 0):
                        self._chat_seqs[chat_id] = seq_val
            except (OSError, ValueError) as exc:
                _log.debug("Ignoring unreadable persisted AppWorldObject file: %s", exc)

        if self._receipts_log_path is not None and self._receipts_log_path.is_file():
            try:
                for line in self._receipts_log_path.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    if not isinstance(rec, dict):
                        continue
                    ev_id = str(rec.get("event_id") or "").strip()
                    seq_val = rec.get("seq")
                    if ev_id:
                        self._receipts_by_event_id[ev_id] = rec
                    if isinstance(seq_val, int) and not isinstance(seq_val, bool) and seq_val > 0:
                        self._receipts_by_seq[seq_val] = rec
            except (OSError, ValueError) as exc:
                _log.debug("Ignoring unreadable persisted AppWorldObject file: %s", exc)

    def _save_state_unlocked(self) -> None:
        if self._state_path is None:
            return
        payload = {
            "schema": APP_OBJECT_SCHEMA,
            "chat_seqs": dict(self._chat_seqs),
            "presence_by_actor": dict(self._presence_by_actor),
            "unread_by_actor_chat": dict(self._unread_by_actor_chat),
            "known_contacts": sorted(self._known_contacts),
            "contacts_by_actor": {aid: sorted(cids) for aid, cids in self._contacts_by_actor.items()},
            "last_exo_state_key": self._last_exo_state_key,
            "reactions_by_msg": dict(self._reactions_by_msg),
        }
        lock_file = self._state_path.with_name(".app_state.lock")
        with file_lock(lock_file):
            atomic_write(self._state_path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def _append_jsonl_unlocked(self, path: Path | None, row: Mapping[str, Any]) -> None:
        if path is None:
            return
        lock_file = path.with_name(f".{path.name}.lock")
        line = (
            json.dumps(dict(row), ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(lock_file), open(path, "ab") as fh:
            fh.write(line)
            fh.flush()

    # -- contact / conversation topology helpers ----------------------------------------

    def dm_chat_id_for_contact(self, actor_id: str, contact_id: str) -> str:
        a = str(actor_id or "").strip()
        c = str(contact_id or "").strip()
        if "owner" in (a, c) or not a or not c:
            return "main"
        if a == c:
            return f"dm:{a}"
        lo, hi = sorted((a, c))
        return f"dm:{lo}:{hi}"

    def _room_slug(self, chat_id: str) -> str:
        """The slug of the room a ``room:<name>`` chat id names, by slug or title."""
        assert self._commons is not None
        return self._commons._resolve_room_slug(chat_id.split(":", 1)[1])

    def _conversation(self, chat_id: str) -> str:
        """The one id of the conversation a chat id reaches in the store that keeps it: a Commons room
        by its slug, however the caller spelled it; any other conversation as named."""
        if chat_id.startswith("room:") and self._commons is not None:
            return f"room:{self._room_slug(chat_id)}"
        return chat_id

    def _chat_place(self, chat_id: str) -> str:
        """The one name of a conversation as a place."""
        return f"chat:{self._conversation(chat_id)}"

    def dm_node_for_contact(self, contact_id: str, *, chat_id: str | None = None) -> str:
        clean_chat = str(chat_id or "").strip()
        if clean_chat:
            return f"chat:{clean_chat}"
        cid = str(contact_id or "owner").strip() or "owner"
        if cid == "owner" or (self._primary_agent_id and cid == self._primary_agent_id):
            return "chat:main"
        if self._primary_agent_id:
            lo, hi = sorted((self._primary_agent_id, cid))
            return f"chat:dm:{lo}:{hi}"
        return f"chat:dm:{cid}"

    def _resolve_participants(
        self,
        *,
        chat_id: str,
        actor_id: str,
        explicit: Iterable[str] | None = None,
        peer_id: str | None = None,
    ) -> list[str]:
        """Who is in a conversation: for a room, those the room store lists; for ``dm:<a>:<b>``, the two it
        names; for any other, those the caller states, or else the owner and this app's agent."""
        cleaned = _clean_str_list(explicit)
        if chat_id.startswith("room:") and self._commons is not None:
            slug = self._room_slug(chat_id)
            info = self._commons.room_info(slug, actor_id=actor_id or "owner")
            if info.get("membership_mode") == "explicit":
                members = list(info.get("members") or ())
                if actor_id and actor_id not in members:
                    members.append(actor_id)
                return members
            space_ids = [str(m.get("id")) for m in self._commons.members() if m.get("id")]
            return _clean_str_list([actor_id, "owner", *space_ids])

        if chat_id.startswith("dm:"):
            parts = [p for p in chat_id.split(":")[1:] if p]
            if len(parts) < 2:
                parts += [*cleaned, *([peer_id] if peer_id else [])]
            return _clean_str_list([actor_id, *parts])

        # Private chat (e.g. "main")
        if cleaned:
            return _clean_str_list([actor_id, *cleaned])
        candidates: list[str] = []
        if actor_id:
            candidates.append(actor_id)
        if peer_id:
            candidates.append(peer_id)
        if "owner" not in candidates:
            candidates.append("owner")
        if self._primary_agent_id and self._primary_agent_id not in candidates:
            candidates.append(self._primary_agent_id)
        return _clean_str_list(candidates)

    def _total_unprocessed_for(self, actor_id: str) -> float:
        dm_unread = sum((self._unread_by_actor_chat.get(actor_id) or {}).values())
        mom_unread = int(self._moments.contact_watermarks(actor_id).get("unread_count") or 0)
        return float(max(0, dm_unread + mom_unread))

    def _canonicalize_token(
        self,
        token: str,
        *,
        actor_id: str = "",
        uri_hint: bool = False,
    ) -> str:
        """Canonicalize in-bounds local paths and ``file://`` URIs to ``resolve_uri().as_uri()``."""
        clean = str(token or "").strip()
        if not clean:
            return ""
        low = clean.lower()
        if low.startswith(("http://", "https://", "data:")):
            return clean
        if not uri_hint and clean.startswith(_LOGICAL_ID_PREFIXES):
            return clean
        if self._substrate is None:
            return clean
        looks_local = (
            uri_hint
            or low.startswith("file:")
            or "/" in clean
            or "\\" in clean
            or (len(clean) >= 3 and clean[1] == ":" and clean[2] in ("/", "\\"))
        )
        if not looks_local:
            return clean
        try:
            return self._substrate.resolve_uri(clean, actor_id=actor_id).as_uri()
        except BoundaryViolationError:
            # Keep raw file:// tokens intact so BrowserWorldObject.get_shared_preview
            # can locate the share event and deterministically enforce resolve_uri rejection.
            if low.startswith("file:"):
                return clean
            if uri_hint:
                raise
            return clean

    def _canonicalize_source_ref(
        self,
        source_ref: Any,
        *,
        actor_id: str = "",
    ) -> tuple[Any, str | None]:
        if source_ref is None:
            return None, None
        if isinstance(source_ref, str):
            s = source_ref.strip()
            if not s:
                return None, None
            canon = self._canonicalize_token(s, actor_id=actor_id, uri_hint=True)
            return canon, canon
        if isinstance(source_ref, Mapping):
            raw_uri = source_ref.get("uri") or source_ref.get("url") or source_ref.get("path")
            if raw_uri is None or not str(raw_uri).strip():
                return dict(source_ref), None
            canon = self._canonicalize_token(str(raw_uri), actor_id=actor_id, uri_hint=True)
            updated = {**dict(source_ref), "uri": canon}
            return updated, canon
        return source_ref, None

    def _canonicalize_media(self, media: Any, *, actor_id: str = "") -> Any:
        if media is None or media == "" or media == []:
            return media
        items = (
            [media]
            if isinstance(media, str | Mapping)
            else list(media)
            if isinstance(media, Iterable)
            else None
        )
        if items is None:
            return media
        out: list[Any] = []
        for item in items:
            if isinstance(item, str):
                s = item.strip()
                if s and not s.lower().startswith("data:"):
                    out.append(self._canonicalize_token(s, actor_id=actor_id, uri_hint=True))
                else:
                    out.append(item)
            elif isinstance(item, Mapping):
                d = dict(item)
                raw_u = d.get("uri") or d.get("url") or d.get("path")
                if (
                    isinstance(raw_u, str)
                    and raw_u.strip()
                    and not raw_u.strip().lower().startswith("data:")
                    and not d.get("image_b64")
                    and not d.get("data_b64")
                ):
                    d["uri"] = self._canonicalize_token(raw_u, actor_id=actor_id, uri_hint=True)
                out.append(d)
            else:
                out.append(item)
        return out

    def _room_vis(self, room: str) -> tuple[str, ...] | None:
        """Who can read a room, as the room store has it now; ``None`` when everyone can."""
        assert self._commons is not None
        info = self._commons.room_info(room, actor_id="owner")  # the owner may look at any room's settings
        if info["membership_mode"] != "explicit":
            return None
        return tuple(info["members"]) or ("owner",)

    def _conversation_vis(self, chat_id: str, participants: Sequence[str]) -> tuple[str, ...] | None:
        """Who can see what is said in a conversation; ``None`` when everyone who can see this object can."""
        if chat_id.startswith("room:") and self._commons is not None:
            return self._room_vis(self._room_slug(chat_id))
        return tuple(participants)

    def _meet_unlocked(self, participants: Sequence[str], vis: tuple[str, ...] | None) -> None:
        """Those who appear together know of each other, and everyone does where everyone can see them."""
        if vis is None:
            self._known_contacts.update(participants)
        for pid in participants:
            self._contacts_by_actor.setdefault(pid, set()).update(participants)

    # -- WorldObject protocol -----------------------------------------------------------

    def spec(self) -> WorldObjectSpec:
        return WorldObjectSpec(
            id=self._object_id,
            kind="app",
            declared_action_count=len(DECLARED_ACTIONS),
            kappa_ext=1,
            kappa_write=1,
            vis=self._vis,
            cap=frozenset({"read", "reversible"}),
        )

    def view(self, actor_id: str) -> dict[str, Any]:
        """What ``actor_id`` can see: per contact the direct conversation, moments and presence, then the
        actor's own unread counts and the rooms (§2.5). ``view("")`` is what everyone can see.

        A direct conversation, a contact nothing public shows, and a room with listed members carry
        ``vis``, the ids of those who can see that block; the rest is public or the viewer's own count.
        """
        viewer = str(actor_id or "").strip()
        with self._lock:
            moment_summary = self._moments.contact_watermarks(viewer)
            by_moment_author = moment_summary.get("by_author") or {}
            rooms_list: list[dict[str, Any]] = []
            if self._commons is not None:
                rooms_list = self._commons.list_rooms(actor_id=viewer)

            public_ids = self._known_contacts | set(self._presence_by_actor) | set(by_moment_author)
            if self._commons is not None:
                public_ids |= {str(m.get("id") or "").strip() for m in self._commons.members()}
            contact_ids = public_ids | self._contacts_by_actor.get(viewer, set())
            for r in rooms_list:
                contact_ids.update(r.get("members") or ())
            contact_ids -= {viewer, ""}

            unread_map = self._unread_by_actor_chat.get(viewer) or {}
            contacts_view: dict[str, dict[str, Any]] = {}
            for cid in sorted(contact_ids):
                mom_info = by_moment_author.get(cid) or {}
                shared_explicit = [
                    {"room": r["id"], "vis": list(r["members"])}
                    for r in rooms_list
                    if r.get("membership_mode") == "explicit"
                    and r.get("can_read", True)
                    and cid in (r.get("members") or ())
                ]
                open_rooms = [
                    r["id"] for r in rooms_list if r.get("membership_mode") == "open_default"
                ]
                pres_entry = self._presence_by_actor.get(cid) or {}
                contacts_view[cid] = {
                    # Someone known only from a private conversation or a room is not shown to others.
                    **({} if cid in public_ids else {"vis": [viewer, cid]}),
                    "contact_id": cid,
                    "role": "owner" if cid == "owner" else "peer",
                    **({"direct": self._direct_block(viewer, cid, unread_map)} if viewer else {}),
                    "moments_node_id": f"moments:{cid}",
                    "unread_moments_count": int(mom_info.get("unread_moments_count") or 0),
                    "latest_moment_id": mom_info.get("latest_moment_id"),
                    "latest_moment_ts": mom_info.get("latest_moment_ts"),
                    "presence": str(pres_entry.get("text") or ""),
                    "channel_bounds": {
                        "can_dm": True,
                        "shared_explicit_rooms": shared_explicit,
                        "open_rooms": open_rooms,
                    },
                }

            own_pres = self._presence_by_actor.get(viewer)
            return {
                "schema": APP_OBJECT_SCHEMA,
                "object_id": self._object_id,
                "actor_id": viewer,
                "presence": dict(own_pres) if isinstance(own_pres, dict) else None,
                "unprocessed_total": self._total_unprocessed_for(viewer),
                "contacts": contacts_view,
                "moments": {
                    "total_count": int(moment_summary.get("total_count") or 0),
                    "unread_count": int(moment_summary.get("unread_count") or 0),
                    "watermark": moment_summary.get("watermark"),
                },
                "rooms": [
                    {
                        "room": r["id"],
                        "title": r["title"],
                        "membership_mode": r.get("membership_mode", "open_default"),
                        "members": list(r.get("members") or ()),
                        "workspace": r.get("workspace"),
                        "can_manage": bool(r.get("can_manage")),
                        "can_read": bool(r.get("can_read", True)),
                        **(
                            # Its members, and a manager outside them, who sees its settings here.
                            {"vis": _clean_str_list([*r["members"], viewer])}
                            if r.get("membership_mode") == "explicit"
                            else {}
                        ),
                    }
                    for r in rooms_list
                ],
            }

    def _direct_block(self, viewer: str, contact_id: str, unread: Mapping[str, int]) -> dict[str, Any]:
        """The direct conversation of ``viewer`` with a contact, as far as ``viewer`` is in it."""
        chat = self.dm_chat_id_for_contact(viewer, contact_id)
        both = {viewer, contact_id}
        last = next(
            (m for m in reversed(self._messages_by_chat.get(chat) or ()) if both <= set(m["participants"])),
            None,
        )
        return {
            "vis": list(last["participants"]) if last else [viewer, contact_id],
            "dm_chat_id": chat,
            "dm_node_id": self.dm_node_for_contact(contact_id, chat_id=chat),
            "unread_dm_count": int(unread.get(chat, 0)),
            "last_interaction_ts": float(last["ts"]) if last else None,
            "last_message_id": str(last["id"]) if last else None,
            "last_message_excerpt": str(last["text"])[:120] if last else "",
        }

    def declared_actions(self, actor_id: str) -> list[dict[str, Any]]:
        del actor_id  # the same for everyone
        return [
            {"action": name, "description": text, "parameters": copy.deepcopy(parameters)}
            for name, (text, parameters) in _ACTIONS.items()
        ]

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        act_actor = str(actor_id or "").strip()
        if not act_actor:
            raise BoundaryViolationError("AppWorldObject.invoke requires a non-empty actor_id")
        act_name = str(action or "").strip()
        if act_name not in DECLARED_ACTIONS:
            raise ValueError(
                f"unknown AppWorldObject action {act_name!r}; expected one of {DECLARED_ACTIONS}"
            )
        payload_args = dict(args or {})

        with self._lock:
            receipt = self._perform(act_actor, act_name, payload_args)
            if receipt.vis is None:  # everyone can see that this actor is here
                self._known_contacts.add(act_actor)
            return receipt

    def _perform(self, act_actor: str, act_name: str, payload_args: dict[str, Any]) -> WorldReceipt:
        if act_name == "send_burst":
            return self._exec_send_burst(act_actor, act_name, payload_args)
        if act_name == "send_message":
            bubbles = payload_args.get("bubbles")
            if bubbles is None:
                txt = payload_args.get("text")
                bubbles = [txt] if txt is not None else []
            merged = {**payload_args, "bubbles": bubbles}
            return self._exec_send_burst(act_actor, act_name, merged)
        if act_name == "react":
            return self._exec_react(act_actor, payload_args)
        if act_name == "set_presence":
            return self._exec_set_presence(act_actor, payload_args)
        if act_name == "publish_moment":
            return self._exec_publish_moment(act_actor, payload_args)
        if act_name == "like_moment":
            return self._exec_like_moment(act_actor, payload_args)
        if act_name == "comment_moment":
            return self._exec_comment_moment(act_actor, payload_args)
        if act_name == "mark_moments_read":
            return self._exec_mark_moments_read(act_actor, payload_args)
        if act_name == "open_dm":
            return self._exec_open_dm(act_actor, payload_args)
        return self._exec_room_action(act_actor, act_name, payload_args)

    # -- action executors (caller holds self._lock) -------------------------------------

    def _persist_single_bubble_unlocked(
        self,
        *,
        chat_id: str,
        actor_id: str,
        text: str,
        ts: float,
        burst_id: str,
        burst_index: int,
        burst_count: int,
        pacing_s: float,
        participants: list[str],
        source_moment_id: str | None,
        source_ref: Any = None,
        uris: Sequence[str] = (),
        has_shared_artifact: bool = False,
        from_owner: bool = False,
    ) -> dict[str, Any]:
        conversation = self._conversation(chat_id)
        if chat_id.startswith("room:") and self._commons is not None:
            slug = self._room_slug(chat_id)
            try:
                room_msg = self._commons.post_message(
                    slug,
                    text,
                    sender_id=actor_id,
                    sender_name=actor_id,
                    from_owner=from_owner,
                    has_shared_artifact=bool(has_shared_artifact),
                    uris=list(uris),
                )
            except PermissionError as exc:
                raise BoundaryViolationError(str(exc)) from exc
            seq_val = int(room_msg["seq"])
            msg_id = str(room_msg["id"])
            eff_ts = float(room_msg.get("time") or ts)
        elif self._chats is not None:
            storage_chat_id = _chats_storage_id(chat_id)
            self._chats.ensure(
                storage_chat_id,
                kind="main" if storage_chat_id == "main" else "new",
                title=chat_id,
            )
            ev_kind = "user" if from_owner else "reply"
            msg_id = f"msg-{uuid.uuid4().hex[:12]}"
            rec_extra: dict[str, Any] = {
                "id": msg_id,
                "message_id": msg_id,
                "text": text,
                "sender": actor_id,
                "burst_id": burst_id,
                "burst_index": burst_index,
                "participants": list(participants),
                "has_shared_artifact": bool(has_shared_artifact),
                **({"from_owner": True} if from_owner else {"explicit": True}),
                **({"source_moment_id": source_moment_id} if source_moment_id else {}),
                **({"source_ref": source_ref} if source_ref is not None else {}),
                **({"uris": list(uris)} if uris else {}),
            }
            chat_row = self._chats.record(storage_chat_id, ev_kind, **rec_extra)
            seq_val = int(chat_row["seq"])
            eff_ts = float(chat_row.get("time") or ts)
        else:
            seq_val = self._chat_seqs.get(conversation, 0) + 1
            self._chat_seqs[conversation] = seq_val
            msg_id = f"msg-{uuid.uuid4().hex[:12]}"
            eff_ts = ts

        row: dict[str, Any] = {
            "id": msg_id,
            "message_id": msg_id,
            "seq": seq_val,
            "ts": eff_ts,
            "server_ts": eff_ts,
            "chat_id": chat_id,
            "sender_id": actor_id,
            "participants": list(participants),
            "text": text,
            "burst_id": burst_id,
            "burst_index": burst_index,
            "burst_count": burst_count,
            "pacing_s": pacing_s,
            "source_moment_id": source_moment_id,
            "has_shared_artifact": bool(has_shared_artifact),
            **({"source_ref": source_ref} if source_ref is not None else {}),
            **({"uris": list(uris)} if uris else {}),
        }
        self._messages_by_chat.setdefault(conversation, []).append(row)
        self._messages_by_id[msg_id] = row
        self._append_jsonl_unlocked(self._messages_log_path, row)
        for pid in participants:
            if pid != actor_id:
                actor_unreads = self._unread_by_actor_chat.setdefault(pid, {})
                actor_unreads[conversation] = actor_unreads.get(conversation, 0) + 1
        if actor_id in self._unread_by_actor_chat:
            self._unread_by_actor_chat[actor_id].pop(conversation, None)
        return row

    def _exec_send_burst(
        self,
        actor_id: str,
        action_name: str,
        args: Mapping[str, Any],
    ) -> WorldReceipt:
        raw_bubbles = args.get("bubbles")
        if not isinstance(raw_bubbles, Sequence) or isinstance(raw_bubbles, str | bytes):
            raise TypeError("bubbles must be a non-empty list of strings")
        if not 1 <= len(raw_bubbles) <= MAX_BURST_BUBBLES:
            raise ValueError(f"bubbles must contain 1..{MAX_BURST_BUBBLES} items")

        clean_bubbles: list[str] = []
        for idx, item in enumerate(raw_bubbles):
            if not isinstance(item, str):
                raise TypeError(f"bubbles[{idx}] must be a string")
            txt = item.strip()
            if not txt:
                raise ValueError(f"bubbles[{idx}] must be non-empty")
            if "\x00" in txt:
                raise ValueError(f"bubbles[{idx}] must not contain NUL bytes")
            clean_bubbles.append(txt[:MAX_BUBBLE_CHARS])

        pacing_list = _normalize_pacing(args.get("pacing_s"), len(clean_bubbles))
        chat_id = _require_no_nul("chat_id", str(args.get("chat_id") or "main").strip() or "main")
        peer_id = str(args.get("peer_id") or "").strip() or None
        source_moment_raw = args.get("source_moment_id")
        source_moment_id: str | None = None
        if source_moment_raw is not None and str(source_moment_raw).strip():
            source_moment_id = str(source_moment_raw).strip()
            if "\x00" in source_moment_id or any(ord(ch) < 0x20 for ch in source_moment_id):
                raise ValueError("source_moment_id contains invalid control characters")

        participants = self._resolve_participants(
            chat_id=chat_id,
            actor_id=actor_id,
            explicit=args.get("participants"),
            peer_id=peer_id,
        )
        norm_source_ref, source_ref_uri = self._canonicalize_source_ref(
            args.get("source_ref"),
            actor_id=actor_id,
        )
        caller_targets = [
            self._canonicalize_token(t, actor_id=actor_id, uri_hint=False)
            for t in _clean_str_list(args.get("target_ids") or args.get("source_refs"))
        ]
        caller_uris = [
            self._canonicalize_token(u, actor_id=actor_id, uri_hint=True)
            for u in _collect_shared_uri_args(args)
        ]
        if source_ref_uri and source_ref_uri not in caller_uris:
            caller_uris.insert(0, source_ref_uri)
        has_art = _has_local_shared_artifact(caller_uris, norm_source_ref)

        burst_id = str(args.get("burst_id") or f"burst-{uuid.uuid4().hex[:12]}").strip()
        # What the receipt declares is worked out before anything is stored: bad input stores nothing.
        declared = {
            WROTE_IN: self._chat_place(chat_id),
            **_cited(source_moment_id, *caller_targets, *caller_uris),
        }
        vis = self._conversation_vis(chat_id, participants)
        base_ts = self._now()
        conversation = self._conversation(chat_id)
        self._meet_unlocked(participants, vis)
        stored_before = len(self._messages_by_chat.get(conversation) or ())
        error = ""
        try:
            for idx, bubble_text in enumerate(clean_bubbles):
                self._persist_single_bubble_unlocked(
                    chat_id=chat_id,
                    actor_id=actor_id,
                    text=bubble_text,
                    ts=base_ts,
                    burst_id=burst_id,
                    burst_index=idx,
                    burst_count=len(clean_bubbles),
                    pacing_s=pacing_list[idx],
                    participants=participants,
                    source_moment_id=source_moment_id,
                    source_ref=norm_source_ref,
                    uris=caller_uris,
                    has_shared_artifact=has_art,
                    from_owner=(actor_id == "owner"),
                )
            self._save_state_unlocked()
        except Exception as exc:
            # Bubbles that were stored before the failure are there: the failed action declares them.
            if len(self._messages_by_chat.get(conversation) or ()) == stored_before:
                raise
            error = str(exc) or type(exc).__name__
        persisted_bubbles = self._messages_by_chat[conversation][stored_before:]

        first = persisted_bubbles[0]
        # Keep caller reference URLs out of receipt.artifacts so WorldEvent.uris records ONLY
        # THIS action's newly shared/attached URIs (#767).
        artifacts: list[str] = [f"chat:{chat_id}"]
        if (
            source_moment_id
            and not _looks_like_uri_or_path_token(source_moment_id)
            and source_moment_id not in artifacts
        ):
            artifacts.append(source_moment_id)
        for tid in caller_targets:
            if tid and not _looks_like_uri_or_path_token(tid) and tid not in artifacts:
                artifacts.append(tid)
        for uri in caller_uris:
            if uri and uri not in artifacts:
                artifacts.append(uri)

        choice_sig = _canonical_hash(
            {
                "chat_id": chat_id,
                "bubbles": clean_bubbles,
                "source_moment_id": source_moment_id,
                "uris": caller_uris,
            }
        )[:8]
        data: dict[str, Any] = {
            "action_key": f"{action_name}:{chat_id}:{choice_sig}",
            "id": first["id"],
            "message_id": first["id"],
            "seq": first["seq"],
            "ts": first["ts"],
            "server_ts": first["ts"],
            "burst_id": burst_id,
            "burst_index": 0,
            "burst_count": len(persisted_bubbles),
            "pacing_s": pacing_list,
            "chat_id": chat_id,
            "participants": list(participants),
            "text": first["text"],
            "source_moment_id": source_moment_id,
            "has_shared_artifact": has_art,
            **({"source_ref": norm_source_ref} if norm_source_ref is not None else {}),
            **({"uris": list(caller_uris)} if caller_uris else {}),
            "bubbles": persisted_bubbles,
            WROTE: [b["id"] for b in persisted_bubbles],
            **declared,
        }
        delta_hash = _canonical_hash({"burst_id": burst_id, "ids": [b["id"] for b in persisted_bubbles]})
        return WorldReceipt(
            ok=not error,
            object_id=self._object_id,
            action=action_name,
            outcome_key=f"{'failed' if error else 'sent'}:{chat_id}:{len(persisted_bubbles)}:{choice_sig}",
            error=error,
            delta_hash=delta_hash,
            ts=first["ts"],
            artifacts=tuple(artifacts),
            data=data,
            vis=vis,
        )

    def _exec_react(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        reaction = " ".join(str(args.get("reaction") or "").split()).strip()
        if not reaction or len(reaction) > 16:
            raise ValueError("reaction must be 1..16 characters")
        active = bool(args.get("active", True))
        chat_id = _require_no_nul("chat_id", str(args.get("chat_id") or "main").strip() or "main")
        target_msg_id = str(args.get("target_message_id") or args.get("message_id") or "").strip()
        target_seq = int(args["target_seq"]) if args.get("target_seq") is not None else None
        if target_msg_id.startswith("seq:"):
            target_msg_id, target_seq = "", int(target_msg_id.split(":", 1)[1])
        if not target_msg_id and target_seq is None:
            msgs = self._messages_by_chat.get(self._conversation(chat_id)) or []
            if not msgs:
                raise ValueError(f"no message in {chat_id!r} to react to")
            target_msg_id = str(msgs[-1]["id"])
        _require_no_nul("reaction", reaction)
        participants = self._resolve_participants(
            chat_id=chat_id,
            actor_id=actor_id,
            explicit=args.get("participants"),
        )
        caller_targets = [
            t
            for t in _clean_str_list(args.get("target_ids"))
            if not _looks_like_uri_or_path_token(t)
        ]
        now_ts = self._now()
        target_msg_id, changed = self._store_reaction_unlocked(
            chat_id, actor_id, reaction, active=active, message_id=target_msg_id, seq=target_seq
        )
        kept = self._messages_by_id.get(target_msg_id)
        if kept is not None and not chat_id.startswith("room:"):  # those the message is between
            participants = _clean_str_list([actor_id, *kept["participants"]])
        rec = {
            "action_key": f"react:{chat_id}:{reaction}",
            "actor_id": actor_id,
            "reaction": reaction,
            "active": active,
            "target_message_id": target_msg_id,
            "chat_id": chat_id,
            "participants": participants,
            "ts": now_ts,
        }
        if actor_id in self._unread_by_actor_chat:
            self._unread_by_actor_chat[actor_id].pop(self._conversation(chat_id), None)
        self._save_state_unlocked()
        artifacts = _clean_str_list([target_msg_id, f"chat:{chat_id}", *caller_targets])
        left = (
            {WROTE: [f"reaction:{target_msg_id}:{actor_id}:{reaction}"], WROTE_IN: self._chat_place(chat_id)}
            if active and changed
            else {}
        )
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="react",
            outcome_key=f"reacted:{chat_id}:{reaction}",
            delta_hash=_canonical_hash(rec),
            ts=now_ts,
            artifacts=tuple(artifacts),
            data={**rec, **left},
            vis=self._conversation_vis(chat_id, participants),
        )

    def _store_reaction_unlocked(
        self, chat_id: str, actor_id: str, reaction: str, *, active: bool, message_id: str, seq: int | None
    ) -> tuple[str, bool]:
        """Set or withdraw a reaction where the conversation's messages are kept.

        The message is addressed by ``message_id`` or, without one, by ``seq``. Returns the one id this
        object's records use for that message, and whether the store's state changed: whether the actor's
        reaction was there before. Raises when the store has no such message.
        """
        conversation = self._conversation(chat_id)
        kept = self._messages_by_id.get(message_id)
        if kept is not None:  # a message that arrived under an id of its own is stored under another
            message_id = str(kept["id"])
        if chat_id.startswith("room:") and self._commons is not None:
            try:
                res = self._commons.set_reaction(
                    self._room_slug(chat_id),
                    reaction,
                    active=active,
                    sender_id=actor_id,
                    sender_name=actor_id,
                    message_id=message_id or None,
                    target_seq=seq,
                    from_owner=(actor_id == "owner"),
                )
            except PermissionError as exc:
                raise BoundaryViolationError(str(exc)) from exc
        elif self._chats is not None:
            if not active:
                raise ValueError("this conversation's store cannot withdraw a reaction; only rooms can")
            storage_chat_id, from_owner = _chats_storage_id(chat_id), actor_id == "owner"
            if message_id:
                seq = int(kept["seq"]) if kept is not None else None
            # The one row when its number is known, otherwise the whole conversation.
            rows = self._chats.read(storage_chat_id, **({"limit": None} if seq is None else {"before": seq + 1, "limit": 1}))
            target = next(
                (
                    r
                    for r in rows
                    if r.get("event") in ("user", "reply")
                    and (r.get("id") == message_id if message_id else r["seq"] == seq)
                ),
                None,
            )
            if target is None:
                raise ValueError(f"no message {message_id or seq!r} in {chat_id!r}")
            there = any(
                r["reaction"] == reaction and r["from_owner"] == from_owner and (from_owner or r["sender"] == actor_id)
                for r in target.get("reactions") or ()
            )
            self._chats.react(
                storage_chat_id, reaction, target_seq=target["seq"], sender=actor_id, from_owner=from_owner
            )
            res = {"message_id": target.get("id"), "target_seq": target["seq"], "changed": not there}
        else:
            target = next(
                (
                    m
                    for m in self._messages_by_chat.get(conversation) or ()
                    if (m["id"] == message_id if message_id else m["seq"] == seq)
                ),
                None,
            )
            if target is None:
                raise ValueError(f"no message {message_id or seq!r} in {chat_id!r}")
            there = self._reactions_by_msg.setdefault(target["id"], [])
            same = [r for r in there if (r["actor_id"], r["reaction"]) == (actor_id, reaction)]
            if active and not same:
                there.append({"actor_id": actor_id, "reaction": reaction})
            elif not active:
                self._reactions_by_msg[target["id"]] = [r for r in there if r not in same]
            res = {"message_id": target["id"], "changed": bool(same) != active}
        stored_id = str(res["message_id"] or f"seq:{res['target_seq']}")
        kept = self._messages_by_id.get(stored_id)
        return str((kept or {}).get("external_message_id") or stored_id), bool(res["changed"])

    def _exec_set_presence(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        raw_text = args.get("presence_text")
        if raw_text is None:
            raw_text = args.get("text", "")
        if not isinstance(raw_text, str):
            raise TypeError("presence_text must be a string")
        clean_text = " ".join(raw_text.split()).strip()[:160]
        chat_id = _require_no_nul("chat_id", str(args.get("chat_id") or "main").strip() or "main")
        now_ts = self._now()

        pres_record = {"actor_id": actor_id, "text": clean_text, "updated": now_ts}
        if clean_text:
            self._presence_by_actor[actor_id] = pres_record
        else:
            self._presence_by_actor.pop(actor_id, None)
        if self._commons is not None:
            self._commons.set_presence(actor_id, actor_id, clean_text)
        if self._chats is not None and getattr(self._chats, "identity", None) is not None:
            ident = self._chats.identity
            if getattr(ident, "id", None) == actor_id and hasattr(ident, "set_presence"):
                ident.set_presence(clean_text, now=now_ts)
        self._save_state_unlocked()

        p_sig = _canonical_hash({"text": clean_text})[:8] if clean_text else "clear"
        data = {
            "action_key": f"set_presence:{p_sig}",
            "actor_id": actor_id,
            "presence_text": clean_text,
            "chat_id": chat_id,
            "ts": now_ts,
        }
        caller_targets = [
            t
            for t in _clean_str_list(args.get("target_ids"))
            if not _looks_like_uri_or_path_token(t)
        ]
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="set_presence",
            outcome_key=f"presence:{p_sig}",
            delta_hash=_canonical_hash(data),
            ts=now_ts,
            artifacts=tuple(caller_targets),
            data=data,
        )

    def _exec_publish_moment(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        caller_targets = [
            self._canonicalize_token(t, actor_id=actor_id, uri_hint=False)
            for t in _clean_str_list(args.get("target_ids") or args.get("source_refs"))
        ]
        caller_uris = [
            self._canonicalize_token(u, actor_id=actor_id, uri_hint=True)
            for u in _collect_shared_uri_args(args)
        ]
        norm_source_ref, source_ref_uri = self._canonicalize_source_ref(
            args.get("source_ref"),
            actor_id=actor_id,
        )
        if source_ref_uri and source_ref_uri not in caller_uris:
            caller_uris.insert(0, source_ref_uri)
        norm_media = self._canonicalize_media(args.get("media"), actor_id=actor_id)
        res = self._moments.publish(
            actor_id,
            text=str(args.get("text") or ""),
            media=norm_media,
            source_ref=norm_source_ref,
            target_ids=[*caller_targets, *caller_uris],
            author_name=args.get("author_name"),
        )
        moment = res["moment"]
        mid = str(moment["id"])
        own_media_uris = [
            str(m_item.get("uri")).strip()
            for m_item in (moment.get("media") or ())
            if isinstance(m_item, Mapping)
            and str(m_item.get("uri") or "").strip()
            and not str(m_item.get("uri") or "").strip().lower().startswith("data:")
        ]
        logical_targets = [t for t in caller_targets if not _looks_like_uri_or_path_token(t)]
        artifacts = _clean_str_list([mid, *logical_targets, *own_media_uris, *caller_uris])
        ts_val = float(moment.get("created_at") or self._now())
        m_sig = _canonical_hash(
            {
                "text": moment.get("text"),
                "media_n": len(moment.get("media") or ()),
                "source_ref": moment.get("source_ref"),
                "uris": caller_uris,
            }
        )[:8]
        receipt_data = {
            **res,
            "moment_id": mid,
            "has_shared_artifact": bool(moment.get("has_shared_artifact", False)),
            "action_key": f"publish_moment:{m_sig}",
            WROTE: [mid],
            **_cited(*caller_targets, *own_media_uris, *caller_uris),
        }
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="publish_moment",
            outcome_key=f"moment:published:{m_sig}",
            delta_hash=_canonical_hash({"moment_id": mid, "ts": ts_val}),
            ts=ts_val,
            artifacts=tuple(artifacts),
            data=receipt_data,
        )

    def _exec_like_moment(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        mid = str(args.get("moment_id") or "").strip()
        liked = args.get("liked", True)
        if not isinstance(liked, bool):
            raise TypeError("liked must be a boolean")
        caller_targets = _clean_str_list(args.get("target_ids"))
        before = self._moments.get_moment(mid, viewer=actor_id) if mid else None
        res = self._moments.like(actor_id, mid, liked=liked)
        now_ts = self._now()
        artifacts = _clean_str_list([mid, *caller_targets])
        newly_liked = liked and before is not None and actor_id not in (before.get("likes") or ())
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="like_moment",
            outcome_key=f"moment:{'liked' if liked else 'unliked'}",
            delta_hash=_canonical_hash({"moment_id": mid, "actor_id": actor_id, "liked": liked}),
            ts=now_ts,
            artifacts=tuple(artifacts),
            data={
                **res,
                "action_key": f"like_moment:{mid}:{liked}",
                **({WROTE: [f"like:{mid}:{actor_id}"], WROTE_IN: mid} if newly_liked else {}),
            },
        )

    def _exec_comment_moment(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        mid = str(args.get("moment_id") or "").strip()
        caller_targets = _clean_str_list(args.get("target_ids"))
        res = self._moments.comment(
            actor_id,
            mid,
            str(args.get("text") or ""),
            author_name=args.get("author_name"),
            reply_to_id=_require_no_nul("reply_to_id", str(args.get("reply_to_id") or "").strip()) or None,
        )
        cmt = res["comment"]
        ts_val = float(cmt.get("created_at") or self._now())
        artifacts = _clean_str_list([mid, str(cmt["id"]), *caller_targets])
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="comment_moment",
            outcome_key=f"moment:commented:{mid}",
            delta_hash=_canonical_hash(cmt),
            ts=ts_val,
            artifacts=tuple(artifacts),
            data={
                **res,
                "action_key": f"comment_moment:{mid}",
                WROTE: [str(cmt["id"])],
                WROTE_IN: mid,
                **_cited(cmt.get("reply_to_id"), *caller_targets),
            },
        )

    def _exec_mark_moments_read(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        mids = args.get("moment_ids")
        if mids is None and args.get("moment_id") is not None:
            mids = [str(args["moment_id"])]
        res = self._moments.mark_read(actor_id, mids or [])
        now_ts = self._now()
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="mark_moments_read",
            outcome_key=f"moments:read:{len(res['marked'])}",
            delta_hash=_canonical_hash({"actor_id": actor_id, "marked": res["marked"]}),
            ts=now_ts,
            artifacts=tuple(res["marked"]),
            data={**res, "action_key": f"mark_moments_read:{len(res['marked'])}"},
            vis=(actor_id,),
        )

    def _exec_open_dm(self, actor_id: str, args: Mapping[str, Any]) -> WorldReceipt:
        """Pure route resolution: 0 messages persisted and 0 moment_id artifacts/ref edges."""
        mid = str(args.get("moment_id") or "").strip()
        res = self._moments.open_dm(
            actor_id,
            mid,
            default_chat_id=str(args.get("chat_id") or "main"),
        )
        return WorldReceipt(
            ok=True,
            object_id=self._object_id,
            action="open_dm",
            outcome_key="dm:route_resolved",
            delta_hash="",
            ts=self._now(),
            artifacts=(),
            data={**res, "action_key": f"open_dm:{mid}"},
            vis=(actor_id,),
        )

    def _exec_room_action(
        self,
        actor_id: str,
        action_name: str,
        args: Mapping[str, Any],
    ) -> WorldReceipt:
        if self._commons is None:
            raise RuntimeError("CommonsSpace is not attached to AppWorldObject")
        now_ts = self._now()
        try:
            if action_name == "create_room":
                raw_members = args.get("members")
                # A room already there that the actor may not see is refused below, never returned.
                already_there = {row["id"] for row in self._commons.list_rooms(actor_id=actor_id)}
                info = self._commons.create_room(
                    str(args.get("room") or args.get("title") or ""),
                    str(args.get("title") or ""),
                    creator_id=actor_id,
                    actor_id=actor_id,
                    members=raw_members,
                    workspace=args.get("workspace"),
                )
                slug = str(info["id"])
                return WorldReceipt(
                    ok=True,
                    object_id=self._object_id,
                    action=action_name,
                    outcome_key=f"room:created:{info['membership_mode']}",
                    delta_hash=_canonical_hash(info),
                    ts=now_ts,
                    artifacts=(f"room:{slug}",),
                    data={
                        "ok": True,
                        **info,
                        "room": slug,
                        "action_key": f"create_room:{slug}",
                        # The room under both names this object's events use for it.
                        **({} if slug in already_there else {WROTE: [f"room:{slug}", f"chat:room:{slug}"]}),
                    },
                    vis=self._room_vis(slug),
                )
            if action_name == "room_info":
                info = self._commons.room_info(str(args.get("room") or ""), actor_id=actor_id)
                return WorldReceipt(
                    ok=True,
                    object_id=self._object_id,
                    action=action_name,
                    outcome_key=f"room:info:{info['membership_mode']}",
                    delta_hash="",
                    ts=now_ts,
                    artifacts=(f"room:{info['room']}",),
                    data={**info, "action_key": f"room_info:{info['room']}"},
                    vis=self._room_vis(info["room"]),
                )
            if action_name == "add_room_member":
                info = self._commons.add_room_member(
                    str(args.get("room") or ""),
                    str(args.get("member_id") or ""),
                    actor_id=actor_id,
                )
                return WorldReceipt(
                    ok=True,
                    object_id=self._object_id,
                    action=action_name,
                    outcome_key="room:member_added",
                    delta_hash=_canonical_hash(info),
                    ts=now_ts,
                    artifacts=(f"room:{info['room']}",),
                    data={**info, "action_key": f"add_room_member:{info['room']}"},
                    vis=self._room_vis(info["room"]),
                )
            if action_name == "remove_room_member":
                info = self._commons.remove_room_member(
                    str(args.get("room") or ""),
                    str(args.get("member_id") or ""),
                    actor_id=actor_id,
                )
                return WorldReceipt(
                    ok=True,
                    object_id=self._object_id,
                    action=action_name,
                    outcome_key="room:member_removed",
                    delta_hash=_canonical_hash(info),
                    ts=now_ts,
                    artifacts=(f"room:{info['room']}",),
                    data={**info, "action_key": f"remove_room_member:{info['room']}"},
                    vis=self._room_vis(info["room"]),
                )
            if action_name == "set_room_workspace":
                info = self._commons.set_room_workspace(
                    str(args.get("room") or ""),
                    args.get("workspace"),
                    actor_id=actor_id,
                )
                return WorldReceipt(
                    ok=True,
                    object_id=self._object_id,
                    action=action_name,
                    outcome_key="room:workspace_set",
                    delta_hash=_canonical_hash(info),
                    ts=now_ts,
                    artifacts=(f"room:{info['room']}",),
                    data={**info, "action_key": f"set_room_workspace:{info['room']}"},
                    vis=self._room_vis(info["room"]),
                )
        except PermissionError as exc:
            raise BoundaryViolationError(str(exc)) from exc
        raise ValueError(f"unsupported room action {action_name!r}")

    # -- substrate event listener (per-bubble events, structural links, receipts) -------

    def _on_substrate_event(self, committed: WorldEvent) -> None:
        if committed.source_id != self._object_id:
            return
        receipt_record = committed.to_dict()
        with self._lock:
            self._receipts_by_event_id[committed.event_id] = receipt_record
            self._receipts_by_seq[committed.seq] = receipt_record
            self._append_jsonl_unlocked(self._receipts_log_path, receipt_record)
            if self._emitting_companion or self._substrate is None:
                return
            substrate = self._substrate

            companion_events: list[WorldEvent] = []
            if committed.kind == "object.invoked" and committed.action == "send_burst":
                data = (committed.payload or {}).get("data") or {}
                bubbles = data.get("bubbles")
                pacing_list = data.get("pacing_s") or []
                if isinstance(bubbles, list) and len(bubbles) > 1:
                    for extra_bubble in bubbles[1:]:
                        if not isinstance(extra_bubble, Mapping):
                            continue
                        b_idx = int(extra_bubble.get("burst_index") or 0)
                        b_chat = str(extra_bubble.get("chat_id") or data.get("chat_id") or "main")
                        b_ts = float(extra_bubble.get("ts") or committed.ts)
                        p_val = (
                            pacing_list[b_idx]
                            if isinstance(pacing_list, list) and b_idx < len(pacing_list)
                            else DEFAULT_PACING_SECONDS
                        )
                        b_parts = list(extra_bubble.get("participants") or ())
                        b_has_art = bool(extra_bubble.get("has_shared_artifact", False))
                        b_sig = _canonical_hash(
                            {"chat_id": b_chat, "idx": b_idx, "text": extra_bubble.get("text")}
                        )[:8]
                        companion_events.append(
                            WorldEvent(
                                seq=0,
                                ts=b_ts,
                                kind="object.invoked",
                                actor_id=committed.actor_id,
                                source_id=self._object_id,
                                target_ids=committed.target_ids,
                                uris=committed.uris,
                                struct_links=committed.struct_links,
                                action="send_bubble",
                                outcome_key=f"bubble:{b_chat}:{b_idx}:{b_sig}",
                                prev_state_key=committed.prev_state_key,
                                vis=committed.vis,
                                caused_by={"kind": "event", "ref_id": committed.event_id},
                                payload={
                                    "ok": True,
                                    "id": extra_bubble.get("id"),
                                    "message_id": extra_bubble.get("id"),
                                    "seq": extra_bubble.get("seq"),
                                    "ts": b_ts,
                                    "server_ts": b_ts,
                                    "burst_id": extra_bubble.get("burst_id"),
                                    "burst_index": b_idx,
                                    "burst_count": len(bubbles),
                                    "pacing_s": p_val,
                                    "chat_id": b_chat,
                                    "participants": b_parts,
                                    "text": extra_bubble.get("text"),
                                    "source_moment_id": extra_bubble.get("source_moment_id"),
                                    "has_shared_artifact": b_has_art,
                                    "data": {
                                        **dict(extra_bubble),
                                        "has_shared_artifact": b_has_art,
                                        "action_key": f"send_bubble:{b_chat}:{b_idx}:{b_sig}",
                                    },
                                },
                            )
                        )
            elif (
                committed.kind == "object.invoked"
                and committed.action == "publish_moment"
                and not committed.struct_links
            ):
                data = (committed.payload or {}).get("data") or {}
                moment = data.get("moment") if isinstance(data.get("moment"), Mapping) else {}
                mid = str(moment.get("id") or "").strip()
                author = committed.actor_id or str(moment.get("author_id") or "")
                if mid and author:
                    dm_node = self.dm_node_for_contact(author)
                    companion_events.append(
                        WorldEvent(
                            seq=0,
                            ts=committed.ts,
                            kind="object.structure",
                            actor_id="",
                            source_id=self._object_id,
                            struct_links=((dm_node, mid), (dm_node, f"moments:{author}")),
                            action="",
                            outcome_key="",
                            vis=committed.vis,
                            caused_by={"kind": "event", "ref_id": committed.event_id},
                            payload={
                                "moment_id": mid,
                                "contact_id": author,
                                "dm_node_id": dm_node,
                            },
                        )
                    )

            if committed.action in ("send_burst", "send_message") or (
                committed.kind == "object.exogenous"
                and (committed.payload or {}).get("exogenous_kind") == "incoming_message"
            ):
                payload = committed.payload or {}
                data = payload.get("data") if isinstance(payload.get("data"), Mapping) else {}
                src_mom = str(
                    payload.get("source_moment_id") or data.get("source_moment_id") or ""
                ).strip()
                c_id = str(payload.get("chat_id") or data.get("chat_id") or "").strip()
                if src_mom and c_id:
                    companion_events.append(
                        WorldEvent(
                            seq=0,
                            ts=committed.ts,
                            kind="object.reference",
                            actor_id="",
                            source_id=src_mom,
                            target_ids=(f"chat:{c_id}",),
                            action="",
                            outcome_key="",
                            vis=committed.vis,
                            caused_by={"kind": "event", "ref_id": committed.event_id},
                            payload={
                                "source_moment_id": src_mom,
                                "chat_id": c_id,
                                "chat_node_id": f"chat:{c_id}",
                            },
                        )
                    )

            if not companion_events:
                return
            self._emitting_companion = True
            try:
                for comp in companion_events:
                    substrate.emit_event(comp)
            finally:
                self._emitting_companion = False

    # -- exogenous arrival emitters (§1.2, §2.1) ----------------------------------------

    def ingest_incoming_message(
        self,
        *,
        sender_id: str,
        text: str,
        sender_role: str | None = None,
        chat_id: str = "main",
        participants: Sequence[str] | None = None,
        message_id: str | None = None,
        source_moment_id: str | None = None,
        burst_id: str | None = None,
        burst_index: int = 0,
        source_ref: Any = None,
        target_ids: Sequence[str] = (),
        uris: Sequence[str] = (),
        server_ts: float | None = None,
        persist_chat: bool = True,
    ) -> WorldEvent:
        """Record an exogenous owner/peer incoming message and emit ``object.exogenous``."""
        if self._substrate is None:
            raise RuntimeError("AppWorldObject must be bound to SharedSubstrate to emit events")
        sid = str(sender_id or "").strip()
        if not sid:
            raise ValueError("sender_id is required")
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("incoming message text must be non-empty")
        role = (
            str(sender_role).strip()
            if sender_role is not None and str(sender_role).strip()
            else ("owner" if sid == "owner" else "peer")
        )
        if role not in ("owner", "peer"):
            raise ValueError("sender_role must be 'owner' or 'peer'")
        clean_chat = _require_no_nul("chat_id", str(chat_id or "main").strip() or "main")
        given_id = _require_no_nul("message_id", str(message_id or "").strip())
        src_moment: str | None = None
        if source_moment_id is not None and str(source_moment_id).strip():
            src_moment = str(source_moment_id).strip()
            if "\x00" in src_moment or any(ord(ch) < 0x20 for ch in src_moment):
                raise ValueError("source_moment_id contains invalid control characters")

        ts_val = round(float(server_ts), 3) if server_ts is not None else self._now()
        with self._lock:
            resolved_participants = self._resolve_participants(
                chat_id=clean_chat,
                actor_id=sid,
                explicit=participants,
            )
            norm_source_ref, source_ref_uri = self._canonicalize_source_ref(source_ref, actor_id=sid)
            canon_targets = [
                self._canonicalize_token(t, actor_id=sid, uri_hint=False)
                for t in _clean_str_list(target_ids)
            ]
            canon_uris = [
                self._canonicalize_token(u, actor_id=sid, uri_hint=True)
                for u in _clean_str_list(uris)
            ]
            if source_ref_uri and source_ref_uri not in canon_uris:
                canon_uris.insert(0, source_ref_uri)
            has_art = _has_local_shared_artifact(canon_uris, norm_source_ref)
            vis = self._conversation_vis(clean_chat, resolved_participants)
            self._meet_unlocked(resolved_participants, vis)

            eff_burst_id = str(burst_id or f"in-{uuid.uuid4().hex[:10]}").strip()
            if persist_chat:
                stored = self._persist_single_bubble_unlocked(
                    chat_id=clean_chat,
                    actor_id=sid,
                    text=clean_text,
                    ts=ts_val,
                    burst_id=eff_burst_id,
                    burst_index=int(burst_index),
                    burst_count=1,
                    pacing_s=0.0,
                    participants=resolved_participants,
                    source_moment_id=src_moment,
                    source_ref=norm_source_ref,
                    uris=canon_uris,
                    has_shared_artifact=has_art,
                    from_owner=(role == "owner"),
                )
                msg_id = given_id or stored["id"]
                if msg_id != stored["id"]:
                    stored["external_message_id"] = msg_id
                    self._messages_by_id[msg_id] = stored
                ts_val = float(stored["ts"])
            else:
                msg_id = given_id or f"msg-{uuid.uuid4().hex[:12]}"
                conversation = self._conversation(clean_chat)
                for pid in resolved_participants:
                    if pid != sid:
                        actor_unreads = self._unread_by_actor_chat.setdefault(pid, {})
                        actor_unreads[conversation] = actor_unreads.get(conversation, 0) + 1

            prev_exo = self._last_exo_state_key
            text_sig = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:8]
            next_exo = f"exo:msg:{sid}:{clean_chat}:{text_sig}"
            self._last_exo_state_key = f"exo:chan:{clean_chat}"
            self._save_state_unlocked()

            merged_targets = _clean_str_list(
                [
                    f"chat:{clean_chat}",
                    *([src_moment] if src_moment else []),
                    *canon_targets,
                    *canon_uris,
                ]
            )
            norm_uris = _clean_str_list([*canon_uris, *(t for t in merged_targets if _looks_like_uri(t))])
            dm_node = self.dm_node_for_contact(sid, chat_id=clean_chat)
            struct_links = ((dm_node, f"moments:{sid}"),)
            substrate = self._substrate

        ev = WorldEvent(
            seq=0,
            ts=ts_val,
            kind="object.exogenous",
            actor_id="",
            source_id=self._object_id,
            target_ids=tuple(merged_targets),
            uris=tuple(norm_uris),
            struct_links=struct_links,
            action="",
            outcome_key=next_exo,
            prev_state_key=prev_exo,
            unprocessed_delta=1.0,
            vis=self._vis if vis is None else vis,
            caused_by={"kind": "exogenous", "ref_id": msg_id},
            payload={
                "exogenous_kind": "incoming_message",
                "message_id": msg_id,
                "sender_id": sid,
                "sender_role": role,
                "chat_id": clean_chat,
                "participants": list(resolved_participants),
                "text": clean_text,
                "server_ts": ts_val,
                "has_shared_artifact": has_art,
                **({"source_moment_id": src_moment} if src_moment else {}),
                **({"source_ref": norm_source_ref} if norm_source_ref is not None else {}),
                **({"uris": list(norm_uris)} if norm_uris else {}),
                **({"burst_id": burst_id, "burst_index": int(burst_index)} if burst_id else {}),
                "data": {WROTE: [msg_id], WROTE_IN: self._chat_place(clean_chat)},
            },
        )
        return substrate.emit_event(ev)

    def ingest_incoming_moment(
        self,
        *,
        sender_id: str,
        text: str = "",
        sender_role: str | None = None,
        author_name: str | None = None,
        media: Any = None,
        source_ref: str | None = None,
        moment_id: str | None = None,
        participants: Sequence[str] | None = None,
        target_ids: Sequence[str] = (),
        server_ts: float | None = None,
        publish_to_store: bool = True,
    ) -> WorldEvent:
        """Record an exogenous owner/peer moment arrival and emit ``object.exogenous``."""
        if self._substrate is None:
            raise RuntimeError("AppWorldObject must be bound to SharedSubstrate to emit events")
        sid = str(sender_id or "").strip()
        if not sid:
            raise ValueError("sender_id is required")
        role = (
            str(sender_role).strip()
            if sender_role is not None and str(sender_role).strip()
            else ("owner" if sid == "owner" else "peer")
        )
        if role not in ("owner", "peer"):
            raise ValueError("sender_role must be 'owner' or 'peer'")

        with self._lock:
            self._known_contacts.add(sid)
            canon_targets = [
                self._canonicalize_token(t, actor_id=sid, uri_hint=False)
                for t in _clean_str_list(target_ids)
            ]
            if publish_to_store:
                norm_source_ref, source_ref_uri = self._canonicalize_source_ref(source_ref, actor_id=sid)
                if source_ref_uri and source_ref_uri not in canon_targets:
                    canon_targets.insert(0, source_ref_uri)
                norm_media = self._canonicalize_media(media, actor_id=sid)
                pub = self._moments.publish(
                    sid,
                    text=text,
                    media=norm_media,
                    source_ref=norm_source_ref,
                    target_ids=canon_targets,
                    author_name=author_name,
                    moment_id=moment_id,
                )
                moment = pub["moment"]
            else:
                if not moment_id:
                    raise ValueError("moment_id is required when publish_to_store=False")
                found = self._moments.get_moment(moment_id)
                if found is None:
                    raise KeyError(f"moment {moment_id!r} not found")
                moment = found

            mid = str(moment["id"])
            ts_val = (
                round(float(server_ts), 3)
                if server_ts is not None
                else float(moment.get("created_at") or self._now())
            )
            resolved_participants = (
                _clean_str_list(participants)
                if participants is not None
                else sorted(self._known_contacts | {sid})
            )
            prev_exo = self._last_exo_state_key
            next_exo = f"exo:moment:{sid}:{mid}"
            self._last_exo_state_key = "exo:chan:moments"
            self._save_state_unlocked()

            moment_targets = [
                self._canonicalize_token(t, actor_id=sid, uri_hint=False)
                for t in (moment.get("target_ids") or ())
            ]
            merged_targets = _clean_str_list([mid, *moment_targets, *canon_targets])
            norm_uris = _clean_str_list([t for t in merged_targets if _looks_like_uri(t)])
            dm_node = self.dm_node_for_contact(sid)
            struct_links = ((dm_node, mid), (dm_node, f"moments:{sid}"))
            substrate = self._substrate

        ev = WorldEvent(
            seq=0,
            ts=ts_val,
            kind="object.exogenous",
            actor_id="",
            source_id=self._object_id,
            target_ids=tuple(merged_targets),
            uris=tuple(norm_uris),
            struct_links=struct_links,
            action="",
            outcome_key=next_exo,
            prev_state_key=prev_exo,
            unprocessed_delta=1.0,
            vis=self._vis,
            caused_by={"kind": "exogenous", "ref_id": mid},
            payload={
                "exogenous_kind": "incoming_moment",
                "moment_id": mid,
                "sender_id": sid,
                "sender_role": role,
                "participants": resolved_participants,
                "text": str(moment.get("text") or ""),
                "media": copy.deepcopy(moment.get("media") or []),
                "source_ref": moment.get("source_ref"),
                "has_shared_artifact": bool(moment.get("has_shared_artifact", False)),
                "server_ts": ts_val,
                "data": {WROTE: [mid]},
            },
        )
        return substrate.emit_event(ev)

    def ingest_incoming_moment_response(
        self,
        *,
        sender_id: str,
        moment_id: str,
        comment: Mapping[str, Any] | None = None,
        sender_role: str | None = None,
    ) -> WorldEvent:
        """Record that someone outside commented on a moment (``comment``: the stored row) or liked it
        (without one). The Moments store holds it already; nothing is stored here."""
        if self._substrate is None:
            raise RuntimeError("AppWorldObject must be bound to SharedSubstrate to emit events")
        sid, mid = str(sender_id or "").strip(), str(moment_id or "").strip()
        if not sid or not mid:
            raise ValueError("sender_id and moment_id are required")
        role = str(sender_role or "").strip() or ("owner" if sid == "owner" else "peer")
        if role not in ("owner", "peer"):
            raise ValueError("sender_role must be 'owner' or 'peer'")
        if comment is not None:
            kind, left = "comment", _require_no_nul("comment id", str(comment.get("id") or "").strip())
            if not left:
                raise ValueError("the stored comment has no id")
        else:
            kind, left = "like", f"like:{mid}:{sid}"
        with self._lock:
            self._known_contacts.add(sid)
            prev_exo = self._last_exo_state_key
            self._last_exo_state_key = "exo:chan:moments"
            self._save_state_unlocked()
            ts_val = float((comment or {}).get("created_at") or self._now())
            dm_node = self.dm_node_for_contact(sid)
            substrate = self._substrate
        reply_to = str((comment or {}).get("reply_to_id") or "").strip()
        return substrate.emit_event(WorldEvent(
            seq=0,
            ts=ts_val,
            kind="object.exogenous",
            actor_id="",
            source_id=self._object_id,
            target_ids=tuple(_clean_str_list([mid, left, reply_to])),
            struct_links=((dm_node, mid),),
            action="",
            outcome_key=f"exo:moment_{kind}:{sid}:{left}",
            prev_state_key=prev_exo,
            unprocessed_delta=1.0,
            vis=self._vis,
            caused_by={"kind": "exogenous", "ref_id": left},
            payload={
                "exogenous_kind": f"incoming_moment_{kind}",
                "moment_id": mid,
                "sender_id": sid,
                "sender_role": role,
                **({"comment_id": left, "text": str(comment.get("text") or "")} if comment is not None else {}),
                **({"reply_to_id": reply_to} if reply_to else {}),
                "server_ts": ts_val,
                "data": {WROTE: [left], WROTE_IN: mid, **_cited(reply_to)},
            },
        ))

    # -- receipt & history queries (§1.4, §2.2) -----------------------------------------

    def get_receipt(self, event_id_or_seq: str | int) -> dict[str, Any] | None:
        """Look up a persisted objective receipt by ``event_id`` or ``seq`` (§1.4)."""
        with self._lock:
            if isinstance(event_id_or_seq, int) and not isinstance(event_id_or_seq, bool):
                rec = self._receipts_by_seq.get(event_id_or_seq)
                return copy.deepcopy(rec) if rec is not None else None
            if isinstance(event_id_or_seq, str):
                rec = self._receipts_by_event_id.get(event_id_or_seq.strip())
                return copy.deepcopy(rec) if rec is not None else None
            return None

    def read_chat_messages(
        self,
        chat_id: str = "main",
        *,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Read persisted conversation bubbles in ascending ``seq`` order with exact server IDs."""
        clean_chat = str(chat_id or "main").strip() or "main"
        with self._lock:
            rows = [
                copy.deepcopy(m)
                for m in (self._messages_by_chat.get(self._conversation(clean_chat)) or ())
                if int(m.get("seq") or 0) > int(after_seq or 0)
            ]
        if limit and limit > 0:
            rows = rows[-int(limit) :]
        return rows


__all__ = [
    "APP_OBJECT_SCHEMA",
    "DECLARED_ACTIONS",
    "DEFAULT_PACING_SECONDS",
    "MAX_BUBBLE_CHARS",
    "MAX_BURST_BUBBLES",
    "MAX_PACING_SECONDS",
    "AppWorldObject",
]
