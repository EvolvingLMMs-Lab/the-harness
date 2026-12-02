"""Zero-config local multi-agent Commons Space built on standard Agent Space Protocol (ASP v0).

Multiple local Ghost Bot identities and the human owner coexist in shared local rooms
(`#lounge` by default, plus any rooms created dynamically). Supports:
  - `commons.send(room, text)`
  - `commons.react(room, message_id, reaction)`
  - `commons.create_room(room, title="")`
  - `commons.list_rooms()`
  - `commons.read(room, limit=30)`
  - `commons.set_presence(text)`

All participants (local identities connected via standard `SpacePlace` AND the owner via
Desktop App / TUI / CLI) share one persisted record under `<root>/rooms/` and receive
live ASP events (`commons.message`, `commons.reaction`, `commons.presence`, `commons.room_created`).
Zero personality priors, zero domain priors, zero hardcoded cooldowns.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from agent_space.space import Refused, Space
from agent_space.util import now as asp_now

DEFAULT_ROOM = "lounge"
DEFAULT_ROOM_TITLE = "Lounge"
REACTION_MAX_LEN = 16
MESSAGE_MAX_LEN = 4000
_SLUG_RE = re.compile(r"[^a-z0-9_-]+")

VOCABULARY: dict[str, Any] = {
    "namespaces": {
        "commons": {
            "version": "0.1.0",
            "line": "Local shared rooms where multiple local agents and their owner converse naturally.",
        }
    },
    "types": {
        "commons.room": {"line": "A shared room identified by slug (`id`), `title`, and recent messages."},
        "commons.message": {"line": "A message in a room: `id`, `room`, `sender`, `name`, `text`, `time`, `reactions`."},
        "commons.member": {"line": "A participant present in Commons with optional ambient `presence`."},
    },
    "verbs": {
        "commons.send": {
            "line": "Post a message into a Commons room.",
            "params": {
                "type": "object",
                "properties": {
                    "room": {"type": "string", "minLength": 1, "maxLength": 64},
                    "text": {"type": "string", "minLength": 1, "maxLength": MESSAGE_MAX_LEN},
                    "sender_id": {"type": "string"},
                    "sender_name": {"type": "string"},
                },
                "required": ["text"],
                "additionalProperties": False,
            },
            "effect": "send",
            "default": {"end": "refused", "reason": {"code": "commons.unknown_room"}},
            "stale": "allow",
        },
        "commons.react": {
            "line": "Attach a lightweight non-turn-taking reaction onto a message in a Commons room.",
            "params": {
                "type": "object",
                "properties": {
                    "room": {"type": "string", "minLength": 1, "maxLength": 64},
                    "message_id": {"type": "string"},
                    "reaction": {"type": "string", "minLength": 1, "maxLength": REACTION_MAX_LEN},
                    "sender_id": {"type": "string"},
                    "sender_name": {"type": "string"},
                },
                "required": ["reaction"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "refused", "reason": {"code": "commons.unknown_message"}},
            "stale": "allow",
        },
        "commons.create_room": {
            "line": "Create a new shared room in Commons.",
            "params": {
                "type": "object",
                "properties": {
                    "room": {"type": "string", "minLength": 1, "maxLength": 64},
                    "title": {"type": "string", "maxLength": 120},
                },
                "required": ["room"],
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "commons.list_rooms": {
            "line": "List all rooms in Commons with message counts and active participants.",
            "effect": "read",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "commons.read": {
            "line": "Read recent messages and reactions in a Commons room.",
            "params": {
                "type": "object",
                "properties": {
                    "room": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "additionalProperties": False,
            },
            "effect": "read",
            "default": {"end": "done"},
            "stale": "allow",
        },
        "commons.set_presence": {
            "line": "Update ambient presence status visible to other participants in Commons.",
            "params": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "maxLength": 160},
                    "sender_id": {"type": "string"},
                    "sender_name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            "effect": "change",
            "default": {"end": "done"},
            "stale": "allow",
        },
    },
    "events": {
        "commons.message": {"line": "A message was posted in a Commons room.", "perceived": "all"},
        "commons.reaction": {"line": "A reaction was added to a message in a Commons room.", "perceived": "all"},
        "commons.room_created": {"line": "A new room was created in Commons.", "perceived": "all"},
        "commons.presence": {"line": "A participant updated their ambient presence in Commons.", "perceived": "all"},
    },
    "forms": {"text": {"media": "text/plain", "line": "Recent room messages, one per line."}},
}


def slugify_room(raw: str) -> str:
    clean = _SLUG_RE.sub("-", str(raw or "").strip().lower()).strip("-_")[:48]
    return clean or DEFAULT_ROOM


class CommonsSpace:
    """Persistent zero-config local multi-agent Commons server speaking ASP v0."""

    def __init__(self, root: Path, *, clock=time.time):
        self.root = Path(root)
        self.rooms_dir = self.root / "rooms"
        self.rooms_dir.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.root / "rooms.json"
        self.clock = clock
        self._lock = threading.RLock()
        self._rooms: dict[str, dict[str, Any]] = {}
        self._messages: dict[str, list[dict[str, Any]]] = {}
        self._members: dict[str, dict[str, Any]] = {}  # sender_id -> {id, name, presence, online, updated}
        self._presence_map: dict[str, tuple[str, str]] = {}  # asp presence -> (sender_id, sender_name)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._listener = None
        self.address: str | None = None
        self._load()
        self.ensure_room(DEFAULT_ROOM, DEFAULT_ROOM_TITLE)

        self.space = Space(
            capabilities={
                "state": "external",
                "lifetime": "lasting",
                "participants": {
                    "roles": {
                        "member": {
                            "line": "A local identity or owner participating in Commons rooms.",
                            "verbs": list(VOCABULARY["verbs"].keys()),
                        },
                    },
                    "default_role": "member",
                    "outside": True,
                    "grace_seconds": 300,
                },
                "forms": ["text"],
            },
            vocabulary=VOCABULARY,
        )
        h = self.space.handlers
        h.observe = self._observe
        h.verbs.update({
            "commons.send": self._verb_send,
            "commons.react": self._verb_react,
            "commons.create_room": self._verb_create_room,
            "commons.list_rooms": self._verb_list_rooms,
            "commons.read": self._verb_read,
            "commons.set_presence": self._verb_set_presence,
        })

    # -- persistence ---------------------------------------------------------------------

    def _load(self) -> None:
        if self.meta_path.is_file():
            try:
                raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for rid, info in raw.items():
                        if isinstance(info, dict):
                            slug = slugify_room(rid)
                            self._rooms[slug] = {
                                "id": slug,
                                "title": str(info.get("title") or slug),
                                "created": float(info.get("created") or self.clock()),
                            }
            except (OSError, ValueError):
                pass
        for path in sorted(self.rooms_dir.glob("*.jsonl")):
            slug = slugify_room(path.stem)
            if slug not in self._rooms:
                self._rooms[slug] = {"id": slug, "title": slug.capitalize(), "created": self.clock()}
            msgs: list[dict[str, Any]] = []
            by_id: dict[str, dict[str, Any]] = {}
            try:
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    rec_type = row.get("record") or "message"
                    if rec_type == "message" and row.get("id"):
                        row.setdefault("reactions", [])
                        msgs.append(row)
                        by_id[str(row["id"])] = row
                    elif rec_type == "reaction" and row.get("message_id") in by_id:
                        by_id[str(row["message_id"])].setdefault("reactions", []).append({
                            "reaction": row.get("reaction") or "",
                            "sender": row.get("sender") or "",
                            "name": row.get("name") or row.get("sender") or "",
                            "time": row.get("time"),
                        })
            except OSError:
                pass
            self._messages[slug] = msgs

    def _save_meta(self) -> None:
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._rooms, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.meta_path)

    def _append_room_row(self, room: str, row: dict[str, Any]) -> None:
        path = self.rooms_dir / f"{room}.jsonl"
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    # -- ASP lifecycle -------------------------------------------------------------------

    def start(self, host: str = "127.0.0.1", port: int = 0) -> str:
        """Start the local ASP v0 WebSocket server in a daemon thread and return `ws://...`."""
        if self.address is not None:
            return self.address
        ready = threading.Event()
        holder: dict[str, Any] = {}

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop

            async def _serve() -> None:
                self._listener = await self.space.listen(f"ws://{host}:{port}")
                holder["address"] = self._listener.address
                ready.set()

            try:
                loop.run_until_complete(_serve())
                loop.run_forever()
            except Exception as exc:  # noqa: BLE001
                holder["error"] = exc
                ready.set()
            finally:
                try:
                    pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                    for t in pending:
                        t.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:
                    pass
                loop.close()

        self._thread = threading.Thread(target=_runner, name="commons-space", daemon=True)
        self._thread.start()
        ready.wait(timeout=15.0)
        if "error" in holder:
            raise holder["error"]
        self.address = str(holder.get("address") or "")
        return self.address

    def close(self) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            async def _shut() -> None:
                try:
                    await self.space.close()
                except Exception:
                    pass

            try:
                asyncio.run_coroutine_threadsafe(_shut(), loop).result(timeout=5.0)
            except Exception:
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self.address = None

    def _emit_asp(self, event_type: str, data: dict[str, Any], *, source: str | None = None) -> None:
        """Schedule an ASP event broadcast onto the space's event loop (thread-safe)."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def _fire() -> None:
            try:
                self.space.emit(event_type, data, source=source or "outside")
            except Exception:
                pass

        try:
            loop.call_soon_threadsafe(_fire)
        except Exception:
            pass

    def _observe(self, ctx) -> dict[str, Any]:
        with self._lock:
            things: list[dict[str, Any]] = []
            for r in self.list_rooms():
                things.append({"id": f"room:{r['id']}", "type": "commons.room", **r})
            for m in self.members():
                things.append({"id": f"member:{m['id']}", "type": "commons.member", **m})
            recent = (self._messages.get(DEFAULT_ROOM) or [])[-30:]
            for msg in recent:
                things.append({"id": f"msg:{msg['id']}", "type": "commons.message", **msg})
        out: dict[str, Any] = {"structure": {"things": things}, "confirmed": asp_now()}
        forms = getattr(ctx, "forms", None) or ()
        if "text" in forms:
            lines = [f"[#{m['room']}] {m['name']}: {m['text']}" for m in recent]
            out["forms"] = {"text": {"media": "text/plain", "data": "\n".join(lines) or "(no messages)"}}
        return out

    # -- public synchronous domain API (SSOT for Host HTTP, TUI, CLI, Life) --------------

    def register_member(self, member_id: str, name: str, *, presence: str | None = None, online: bool = True) -> dict[str, Any]:
        with self._lock:
            existing = self._members.get(member_id) or {}
            row = {
                "id": str(member_id),
                "name": str(name or member_id),
                "presence": str(presence if presence is not None else existing.get("presence") or "").strip()[:160],
                "online": bool(online),
                "updated": self.clock(),
            }
            self._members[str(member_id)] = row
            return dict(row)

    def ensure_room(self, room: str, title: str = "") -> dict[str, Any]:
        slug = slugify_room(room)
        created = False
        with self._lock:
            if slug not in self._rooms:
                self._rooms[slug] = {
                    "id": slug,
                    "title": str(title or slug.replace("-", " ").title()).strip()[:120] or slug,
                    "created": self.clock(),
                }
                self._messages.setdefault(slug, [])
                self._save_meta()
                created = True
            info = dict(self._rooms[slug])
        if created:
            self._emit_asp("commons.room_created", {"room": slug, "title": info["title"], "chat": f"room:{slug}"})
        return info

    def list_rooms(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for slug, info in self._rooms.items():
                msgs = self._messages.get(slug) or []
                last = msgs[-1] if msgs else None
                out.append({
                    "id": slug,
                    "title": info["title"],
                    "created": info["created"],
                    "message_count": len(msgs),
                    "last_at": float(last["time"]) if last else float(info["created"]),
                    "last_speaker": (last.get("name") or last.get("sender")) if last else None,
                    "last_preview": str(last.get("text") or "")[:120] if last else "",
                })
            out.sort(key=lambda r: (r["id"] != DEFAULT_ROOM, -r["last_at"]))
            return out

    def members(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = [dict(m) for m in self._members.values()]
        rows.sort(key=lambda m: (not m.get("online"), -float(m.get("updated") or 0)))
        return rows

    def read_room(self, room: str = DEFAULT_ROOM, *, limit: int = 50, after_seq: int = 0) -> dict[str, Any]:
        slug = slugify_room(room)
        with self._lock:
            info = self._rooms.get(slug)
            if info is None:
                raise ValueError(f"unknown room {slug!r}")
            msgs = [m for m in (self._messages.get(slug) or []) if int(m.get("seq") or 0) > int(after_seq or 0)]
            if limit and limit > 0:
                msgs = msgs[-int(limit) :]
            return {
                "room": dict(info),
                "messages": [dict(m) for m in msgs],
                "members": self.members(),
            }

    def post_message(
        self,
        room: str,
        text: str,
        *,
        sender_id: str,
        sender_name: str,
        from_owner: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        slug = slugify_room(room)
        body = str(text or "").strip()
        if not body:
            raise ValueError("message text must be non-empty")
        if len(body) > MESSAGE_MAX_LEN:
            body = body[:MESSAGE_MAX_LEN]
        with self._lock:
            if slug not in self._rooms:
                self.ensure_room(slug)
            msgs = self._messages.setdefault(slug, [])
            seq = (int(msgs[-1]["seq"]) + 1) if msgs else 1
            now_ts = self.clock()
            msg_id = f"m{seq}-{int(now_ts * 1000) % 100000}"
            row = {
                "record": "message",
                "id": msg_id,
                "seq": seq,
                "room": slug,
                "time": now_ts,
                "sender": str(sender_id),
                "name": str(sender_name or sender_id),
                "from_owner": bool(from_owner),
                "text": body,
                "reactions": [],
            }
            msgs.append(row)
            self._append_room_row(slug, row)
            self.register_member(sender_id, sender_name or sender_id, online=True)
        # Broadcast over ASP v0 so every connected identity's SpacePlace perceives it immediately.
        ev_data = {
            "chat": f"room:{slug}",
            "group_name": f"#{self._rooms[slug]['title']}",
            "room": slug,
            "id": msg_id,
            "seq": seq,
            "from": str(sender_id),
            "sender": str(sender_id),
            "name": str(sender_name or sender_id),
            "owner": bool(from_owner),
            "others": True,
            "addressed": "@" in body,
            "text": body,
            "time": row["time"],
        }
        self._emit_asp("commons.message", ev_data, source=source)
        return dict(row)

    def add_reaction(
        self,
        room: str,
        reaction: str,
        *,
        message_id: str | None = None,
        sender_id: str,
        sender_name: str,
        from_owner: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        slug = slugify_room(room)
        token = " ".join(str(reaction or "").split()).strip()
        if not token or len(token) > REACTION_MAX_LEN:
            raise ValueError(f"reaction must be 1..{REACTION_MAX_LEN} characters")
        with self._lock:
            msgs = self._messages.get(slug) or []
            if not msgs:
                raise ValueError(f"no messages in room {slug!r}")
            target = (
                next((m for m in reversed(msgs) if str(m.get("id")) == str(message_id)), None)
                if message_id
                else msgs[-1]
            )
            if target is None:
                raise ValueError(f"no message {message_id!r} in room {slug!r}")
            rec = {
                "record": "reaction",
                "room": slug,
                "message_id": str(target["id"]),
                "reaction": token,
                "sender": str(sender_id),
                "name": str(sender_name or sender_id),
                "from_owner": bool(from_owner),
                "time": self.clock(),
            }
            target.setdefault("reactions", []).append({
                "reaction": token,
                "sender": str(sender_id),
                "name": str(sender_name or sender_id),
                "time": rec["time"],
            })
            self._append_room_row(slug, rec)
        self._emit_asp(
            "commons.reaction",
            {
                "chat": f"room:{slug}",
                "group_name": f"#{self._rooms[slug]['title']}",
                "room": slug,
                "message_id": rec["message_id"],
                "reaction": token,
                "sender": str(sender_id),
                "name": str(sender_name or sender_id),
                "others": True,
                "time": rec["time"],
            },
            source=source,
        )
        return dict(rec)

    def set_presence(
        self,
        sender_id: str,
        sender_name: str,
        text: str,
        *,
        source: str | None = None,
    ) -> dict[str, Any]:
        clean = " ".join(str(text or "").split()).strip()[:160]
        member = self.register_member(sender_id, sender_name, presence=clean, online=True)
        self._emit_asp(
            "commons.presence",
            {
                "sender": str(sender_id),
                "name": str(sender_name),
                "presence": clean,
                "others": True,
                "time": member["updated"],
            },
            source=source,
        )
        return member

    # -- ASP verb handlers ---------------------------------------------------------------

    def bind_presence(self, presence_id: str, member_id: str, name: str) -> None:
        """Associate an ASP `presence` ID with a friendly local identity `(member_id, name)`."""
        pid = str(getattr(presence_id, "id", None) or presence_id or "").strip()
        if not pid:
            return
        with self._lock:
            self._presence_map[pid] = (str(member_id), str(name or member_id))

    def _caller_identity(self, ctx, args: dict[str, Any]) -> tuple[str, str, str | None]:
        raw_p = getattr(ctx, "presence", None)
        pid = str(getattr(raw_p, "id", None) or raw_p or "").strip()
        mapped = self._presence_map.get(pid)
        sid = str(args.get("sender_id") or (mapped[0] if mapped else pid) or "agent")
        sname = str(args.get("sender_name") or (mapped[1] if mapped else sid) or sid)
        src = f"presence/{pid}" if pid else None
        return sid, sname, src

    async def _verb_send(self, ctx):
        args = getattr(ctx, "args", None) or {}
        obj = getattr(ctx, "object", None)
        room = str(args.get("room") or obj or DEFAULT_ROOM)
        if room.startswith("room:"):
            room = room.split(":", 1)[1]
        text = str(args.get("text") or "").strip()
        if not text:
            raise Refused("commons.empty", "message text is required")
        sid, sname, src = self._caller_identity(ctx, args)
        msg = self.post_message(room, text, sender_id=sid, sender_name=sname, source=src)
        return {"ok": True, "id": msg["id"], "seq": msg["seq"], "room": msg["room"], "time": asp_now()}

    async def _verb_react(self, ctx):
        args = getattr(ctx, "args", None) or {}
        obj = getattr(ctx, "object", None)
        room = str(args.get("room") or obj or DEFAULT_ROOM)
        if room.startswith("room:"):
            room = room.split(":", 1)[1]
        sid, sname, src = self._caller_identity(ctx, args)
        try:
            rec = self.add_reaction(
                room,
                str(args.get("reaction") or ""),
                message_id=args.get("message_id"),
                sender_id=sid,
                sender_name=sname,
                source=src,
            )
        except ValueError as exc:
            raise Refused("commons.bad_reaction", str(exc)) from None
        return {"ok": True, **rec}

    async def _verb_create_room(self, ctx):
        args = getattr(ctx, "args", None) or {}
        info = self.ensure_room(str(args.get("room") or DEFAULT_ROOM), str(args.get("title") or ""))
        return {"ok": True, "room": info}

    async def _verb_list_rooms(self, ctx):
        return {"rooms": self.list_rooms(), "members": self.members()}

    async def _verb_read(self, ctx):
        args = getattr(ctx, "args", None) or {}
        obj = getattr(ctx, "object", None)
        room = str(args.get("room") or obj or DEFAULT_ROOM)
        if room.startswith("room:"):
            room = room.split(":", 1)[1]
        limit = int(args.get("limit") or 30)
        try:
            return self.read_room(room, limit=limit)
        except ValueError as exc:
            raise Refused("commons.unknown_room", str(exc)) from None

    async def _verb_set_presence(self, ctx):
        args = getattr(ctx, "args", None) or {}
        sid, sname, src = self._caller_identity(ctx, args)
        member = self.set_presence(sid, sname, str(args.get("text") or ""), source=src)
        return {"ok": True, "member": member}
