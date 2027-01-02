"""Lossless compatibility adapter for legacy `agents/<partner_id>/sessions/chats.db`
and `<home>/commons/` (and legacy `<data>/commons/rooms/`) data.

Guarantees:
- Never mutates or degrades existing `sessions/chats.db` tables or schemas.
- Filters out internal `QUIET` trace rows (`model_request`, `task_step`, `turn_started`,
  `compacted`, etc.) and never reads `state.json`.
- Maps `chat == "main"` onto the canonical unordered DM pair key `dm:<lo>:<hi>`
  between `(bootstrap_admin_id, partner_id)` so legacy DMs and newly initiated
  `POST /api/talk/dm` threads never duplicate.
- Continuously syncs Commons rooms from both `CommonsSpace`'s flat
  `rooms/<slug>.jsonl` + `rooms.json` format and legacy directory-layout
  `rooms/<slug>/{room.json,messages.jsonl}` into `th_commons_<slug>` threads.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from .db import PlatformDB

LEGACY_QUIET_EVENTS: frozenset[str] = frozenset({
    "model_request",
    "model_reply",
    "model_cancelled",
    "wake_queued",
    "compacted",
    "opened",
    "intention",
    "turn_started",
    "queue",
    "task_step",
    "checkpoint",
    "life",
    "dreamed",
    "deferred",
    "awake",
    "approval_answer",
    "queued",
    "action",
    "outcome",
    "learned",
    "summary",
    "interrupted",
    "woken",
    "done",
    "handoff_status",
})

LEGACY_INTERNAL_CHATS: frozenset[str] = frozenset({"__maintenance__"})
VISIBLE_LEGACY_EVENTS: frozenset[str] = frozenset({"user", "reply", "reaction", "system", "event"})


def make_dm_pair_key(participant_a: str, participant_b: str) -> str:
    """Canonical unordered pair key for any two participants (zero special-casing)."""
    a = str(participant_a or "").strip()
    b = str(participant_b or "").strip()
    lo, hi = (a, b) if a <= b else (b, a)
    return f"dm:{lo}:{hi}"


def _stable_legacy_thread_id(partner_id: str, chat_id: str) -> str:
    digest = hashlib.sha256(f"{partner_id}\0{chat_id}".encode("utf-8")).hexdigest()[:16]
    return f"th_leg_{digest}"


def _open_readonly_sqlite(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    try:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error:
            return None


def _read_legacy_chat_meta(agent_dir: Path, chat_id: str) -> dict[str, Any]:
    meta_path = agent_dir / "sessions" / chat_id / "meta.json"
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class LegacyChatsDbAdapter:
    """Discovers and projects existing `agents/*/sessions/chats.db` and Commons rooms."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        *,
        bootstrap_admin_id: str,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents").resolve()
        self.db = db
        self.bootstrap_admin_id = str(bootstrap_admin_id)
        self._commons_sync_sig: dict[str, Any] = {}

    def commons_roots(self) -> list[Path]:
        """Return candidate Commons roots in priority order (`agents_root.parent / 'commons'` first,
        then `root / 'commons'` if distinct for backward-compatible tests)."""
        primary = (self._agents_root.parent / "commons").resolve()
        fallback = (self.root / "commons").resolve()
        if fallback != primary:
            return [primary, fallback]
        return [primary]

    def commons_root(self) -> Path:
        """Return the primary Commons root directory (`agents_root.parent / 'commons'`),
        falling back to `root / 'commons'` only when primary does not exist and fallback does."""
        roots = self.commons_roots()
        primary = roots[0]
        if (
            (primary / "rooms").is_dir()
            or (primary / "files").is_dir()
            or (primary / "rooms.json").is_file()
        ):
            return primary
        if len(roots) > 1:
            fb = roots[1]
            if (fb / "rooms").is_dir() or (fb / "files").is_dir() or (fb / "rooms.json").is_file():
                return fb
        return primary

    def commons_files_dir(self) -> Path:
        """Return the Commons shared files directory (`<commons_root>/files`)."""
        for root in self.commons_roots():
            candidate = root / "files"
            if candidate.is_dir():
                return candidate
        return self.commons_root() / "files"

    def _active_agent_ids(self) -> list[str]:
        agents_dir = self._agents_root
        if not agents_dir.is_dir():
            return []
        active: list[str] = []
        try:
            for entry in sorted(agents_dir.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                if (entry / "retired.json").exists():
                    continue
                active.append(entry.name)
        except OSError:
            pass
        return active

    def chats_db_path(self, partner_id: str) -> Path:
        return self._agents_root / str(partner_id) / "sessions" / "chats.db"

    def sync_legacy_threads(self) -> None:
        """Scan `<agents_root>/*/sessions/chats.db` and Commons rooms, syncing into `talk_*`."""
        agents_dir = self._agents_root
        if agents_dir.is_dir():
            for entry in sorted(agents_dir.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                partner_id = entry.name
                db_path = entry / "sessions" / "chats.db"
                if not db_path.is_file():
                    continue
                self._sync_partner_db(partner_id, entry, db_path)
        self._sync_commons_rooms()

    def _sync_partner_db(self, partner_id: str, agent_dir: Path, db_path: Path) -> None:
        conn = _open_readonly_sqlite(db_path)
        if conn is None:
            return
        try:
            tables = {
                str(r["name"])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "records" not in tables:
                return
            chat_rows = conn.execute(
                "SELECT chat, MIN(COALESCE(time, 0)) AS first_ts, MAX(COALESCE(time, 0)) AS last_ts "
                "FROM records WHERE event IN ('user', 'reply') GROUP BY chat"
            ).fetchall()
        except sqlite3.Error:
            return
        finally:
            conn.close()

        now = self.db.now()
        for crow in chat_rows:
            chat_id = str(crow["chat"] or "").strip()
            if (
                not chat_id
                or chat_id in LEGACY_INTERNAL_CHATS
                or chat_id.startswith("talk_")
                or chat_id == "place-commons"
                or chat_id.startswith("place-commons-")
            ):
                continue
            meta = _read_legacy_chat_meta(agent_dir, chat_id)
            if meta.get("kind") in ("maintenance", "talk") or meta.get("place") == "commons":
                continue
            first_ts = float(crow["first_ts"] or 0.0) or now
            last_ts = float(crow["last_ts"] or 0.0) or first_ts
            title = str(meta.get("title") or (partner_id if chat_id == "main" else chat_id))

            is_primary_dm = chat_id == "main"
            pair_key = make_dm_pair_key(self.bootstrap_admin_id, partner_id) if is_primary_dm else None

            with self.db.transaction() as pconn:
                existing = pconn.execute(
                    "SELECT thread_id, updated_ts, legacy_partner_id, legacy_chat_id "
                    "FROM talk_threads WHERE legacy_partner_id = ? AND legacy_chat_id = ?",
                    (partner_id, chat_id),
                ).fetchone()
                if existing is None and pair_key is not None:
                    existing = pconn.execute(
                        "SELECT thread_id, updated_ts, legacy_partner_id, legacy_chat_id "
                        "FROM talk_threads WHERE dm_pair_key = ?",
                        (pair_key,),
                    ).fetchone()
                    if existing is not None:
                        tid = str(existing["thread_id"])
                        msg_max_row = pconn.execute(
                            "SELECT MAX(created_at) AS ts FROM talk_messages WHERE thread_id = ?",
                            (tid,),
                        ).fetchone()
                        effective_ts = max(last_ts, float((msg_max_row["ts"] if msg_max_row else 0.0) or 0.0))
                        pconn.execute(
                            "UPDATE talk_threads SET legacy_partner_id = ?, legacy_chat_id = ?, "
                            "updated_ts = ? WHERE thread_id = ?",
                            (partner_id, chat_id, effective_ts, tid),
                        )
                        continue
                if existing is not None:
                    tid = str(existing["thread_id"])
                    msg_max_row = pconn.execute(
                        "SELECT MAX(created_at) AS ts FROM talk_messages WHERE thread_id = ?",
                        (tid,),
                    ).fetchone()
                    effective_ts = max(last_ts, float((msg_max_row["ts"] if msg_max_row else 0.0) or 0.0))
                    if abs(effective_ts - float(existing["updated_ts"] or 0.0)) > 1e-6:
                        pconn.execute(
                            "UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?",
                            (effective_ts, tid),
                        )
                    continue

                thread_id = _stable_legacy_thread_id(partner_id, chat_id)
                pconn.execute(
                    "INSERT INTO talk_threads "
                    "(thread_id, thread_type, dm_pair_key, title, creator_id, legacy_partner_id, legacy_chat_id, updated_ts, created_at) "
                    "VALUES (?, 'dm', ?, ?, ?, ?, ?, ?, ?)",
                    (
                        thread_id,
                        pair_key,
                        title,
                        self.bootstrap_admin_id,
                        partner_id,
                        chat_id,
                        last_ts,
                        first_ts,
                    ),
                )
                for member_id in sorted({self.bootstrap_admin_id, partner_id}):
                    pconn.execute(
                        "INSERT OR IGNORE INTO talk_members "
                        "(thread_id, participant_id, role, joined_at) VALUES (?, ?, 'member', ?)",
                        (thread_id, member_id, first_ts),
                    )

    def read_legacy_messages(
        self,
        thread_id: str,
        partner_id: str,
        chat_id: str,
    ) -> list[dict[str, Any]]:
        """Project user-facing messages from `agents/<partner_id>/sessions/chats.db`."""
        db_path = self.chats_db_path(partner_id)
        conn = _open_readonly_sqlite(db_path)
        if conn is None:
            return []
        try:
            rows = conn.execute(
                "SELECT seq, event, time, payload FROM records WHERE chat = ? ORDER BY seq ASC",
                (chat_id,),
            ).fetchall()
        except sqlite3.Error:
            return []
        finally:
            conn.close()

        messages: list[dict[str, Any]] = []
        by_seq: dict[int, dict[str, Any]] = {}
        reaction_states: dict[tuple[int, str, str], tuple[int, bool]] = {}

        for row in rows:
            event = str(row["event"] or "")
            if event in LEGACY_QUIET_EVENTS:
                continue
            if event not in VISIBLE_LEGACY_EVENTS:
                continue
            try:
                data = json.loads(row["payload"]) if row["payload"] else {}
            except ValueError:
                data = {}
            if not isinstance(data, dict):
                data = {}
            seq = int(row["seq"])
            ts = float(row["time"] if row["time"] is not None else data.get("time") or 0.0)

            if event == "reaction":
                target_seq = data.get("target_seq")
                emoji = str(data.get("reaction") or "").strip()
                sender = str(data.get("sender") or self.bootstrap_admin_id).strip() or self.bootstrap_admin_id
                active = data.get("active") is not False
                rev = int(data.get("reaction_rev")) if isinstance(data.get("reaction_rev"), int) else seq
                if isinstance(target_seq, int) and emoji:
                    key = (target_seq, emoji, sender)
                    prev = reaction_states.get(key)
                    if prev is None or rev >= prev[0]:
                        reaction_states[key] = (rev, active)
                continue

            if event == "reply":
                # Proactive DM replies mirrored into `talk_messages` carry `talk_msg_id`
                # or `mirrored_to_talk` so they are never duplicated at negative msg_seq.
                if data.get("talk_msg_id") or data.get("mirrored_to_talk"):
                    continue
                text = str(data.get("text") or "")
                if not text:
                    continue
                sender_id = partner_id
                kind = "text"
            elif event == "event":
                # Only project external messages with text; ignore internal system noise.
                payload_sub = data.get("data") if isinstance(data.get("data"), dict) else {}
                text = str(payload_sub.get("text") or data.get("text") or "").strip()
                if not text:
                    continue
                sender_id = str(data.get("sender") or partner_id).strip() or partner_id
                kind = "text"
            elif event == "user":
                text = str(data.get("text") or "")
                attachments = data.get("files") or data.get("attachments") or []
                if not text and not attachments:
                    continue
                sender_id = self.bootstrap_admin_id
                kind = "text"
            else:
                text = str(data.get("text") or "").strip()
                if not text:
                    continue
                sender_id = str(data.get("sender") or partner_id).strip() or partner_id
                kind = "system"

            attachments_raw = data.get("files") or data.get("attachments") or []
            attachments = attachments_raw if isinstance(attachments_raw, list) else []
            msg_id = f"legacy:{partner_id}:{chat_id}:{seq}"
            msg = {
                "msg_seq": -1000000 + seq,  # negative seq orders cleanly before new app talk_messages
                "id": msg_id,
                "msg_id": msg_id,
                "thread_id": thread_id,
                "sender_id": sender_id,
                "kind": kind,
                "text": text,
                "reply_to_id": data.get("reply_to_id"),
                "attachments": attachments,
                "sticker_id": None,
                "task_ref": None,
                "mentions": [],
                "reactions": {},
                "delivery_priority": "normal",
                "recalled": False,
                "recalled_text": None,
                "created_at": ts,
                "legacy": True,
            }
            messages.append(msg)
            by_seq[seq] = msg

        for (target_seq, emoji, sender), (_rev, active) in reaction_states.items():
            if not active:
                continue
            target = by_seq.get(target_seq)
            if target is not None:
                users = target["reactions"].setdefault(emoji, [])
                if sender not in users:
                    users.append(sender)

        return messages

    @staticmethod
    def _file_sig(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
            return (int(st.st_size), int(st.st_mtime_ns))
        except OSError:
            return None

    def _normalize_commons_actor(self, raw_id: Any, *, from_owner: bool = False) -> str:
        sid = str(raw_id or "").strip()
        if from_owner and sid in ("", "owner", "local"):
            return self.bootstrap_admin_id
        if sid in ("", "local"):
            return self.bootstrap_admin_id
        if sid == "owner":
            return self.bootstrap_admin_id
        return sid

    def _commons_dir_signature(self, commons_dir: Path, active_agents: tuple[str, ...]) -> tuple[Any, ...]:
        rooms_json_sig = self._file_sig(commons_dir / "rooms.json")
        entries: list[tuple[str, Any]] = []
        rooms_dir = commons_dir / "rooms"
        if rooms_dir.is_dir():
            try:
                for item in sorted(rooms_dir.iterdir()):
                    if item.name.startswith("."):
                        continue
                    if item.is_file() and item.suffix == ".jsonl":
                        entries.append(("flat:" + item.name, self._file_sig(item)))
                    elif item.is_dir():
                        entries.append((
                            "dir:" + item.name,
                            self._file_sig(item / "room.json"),
                            self._file_sig(item / "messages.jsonl"),
                        ))
            except OSError:
                pass
        return (rooms_json_sig, tuple(entries), active_agents)

    def _sync_commons_rooms(self, *, force: bool = False) -> None:
        """Continuously sync Commons rooms (flat `rooms/<slug>.jsonl` + `rooms.json` and
        legacy directory-layout `rooms/<slug>/{room.json,messages.jsonl}`) into `th_commons_<slug>`."""
        active_agents = tuple(self._active_agent_ids())
        for commons_dir in self.commons_roots():
            rooms_json = commons_dir / "rooms.json"
            rooms_dir = commons_dir / "rooms"
            if not rooms_json.is_file() and not rooms_dir.is_dir():
                continue
            key = str(commons_dir)
            sig = self._commons_dir_signature(commons_dir, active_agents)
            if not force and self._commons_sync_sig.get(key) == sig:
                continue
            self._sync_commons_dir(commons_dir, active_agents)
            self._commons_sync_sig[key] = sig

    def _sync_commons_dir(self, commons_dir: Path, active_agents: tuple[str, ...]) -> None:
        now = self.db.now()
        rooms_meta: dict[str, dict[str, Any]] = {}
        rooms_json = commons_dir / "rooms.json"
        if rooms_json.is_file():
            try:
                loaded = json.loads(rooms_json.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k, v in loaded.items():
                        if isinstance(v, dict):
                            slug = str(v.get("id") or k).strip()
                            if slug:
                                rooms_meta[slug] = dict(v)
            except (OSError, ValueError):
                pass

        rooms_dir = commons_dir / "rooms"
        flat_files: dict[str, Path] = {}
        dir_folders: dict[str, Path] = {}
        if rooms_dir.is_dir():
            try:
                for entry in sorted(rooms_dir.iterdir()):
                    if entry.name.startswith("."):
                        continue
                    if entry.is_file() and entry.suffix == ".jsonl":
                        flat_files[entry.stem] = entry
                    elif entry.is_dir():
                        dir_folders[entry.name] = entry
            except OSError:
                pass

        all_slugs = sorted(set(rooms_meta.keys()) | set(flat_files.keys()) | set(dir_folders.keys()))
        if not all_slugs:
            return

        with self.db.transaction() as conn:
            for slug in all_slugs:
                meta: dict[str, Any] = dict(rooms_meta.get(slug) or {})
                is_dir_layout = False
                folder = dir_folders.get(slug)
                if folder is not None and not flat_files.get(slug):
                    is_dir_layout = True
                    meta_file = folder / "room.json"
                    if meta_file.is_file():
                        try:
                            loaded_dir_meta = json.loads(meta_file.read_text(encoding="utf-8"))
                            if isinstance(loaded_dir_meta, dict):
                                meta = {**loaded_dir_meta, **meta}
                        except (OSError, ValueError):
                            pass

                thread_id = f"th_commons_{slug}"
                title = str(meta.get("title") or slug).strip() or slug
                raw_creator = meta.get("creator") or meta.get("created_by") or self.bootstrap_admin_id
                creator_id = self._normalize_commons_actor(raw_creator, from_owner=(str(raw_creator) in ("owner", "local")))
                created_at = float(meta.get("created") or meta.get("created_at") or now)

                membership_mode = str(meta.get("membership_mode") or "open_default").strip().lower()
                is_explicit = (not is_dir_layout) and membership_mode == "explicit"
                members: set[str] = set()
                if is_explicit:
                    raw_members = meta.get("members") or ()
                    for m in raw_members:
                        norm_m = self._normalize_commons_actor(m)
                        if norm_m:
                            members.add(norm_m)
                    if creator_id:
                        members.add(creator_id)
                else:
                    for m in (meta.get("members") or ()):
                        norm_m = self._normalize_commons_actor(m)
                        if norm_m:
                            members.add(norm_m)
                    members.add(creator_id)
                    members.add(self.bootstrap_admin_id)
                    members.update(active_agents)

                msgs_file = flat_files.get(slug) or (folder / "messages.jsonl" if folder is not None else None)
                parsed_msgs: list[dict[str, Any]] = []
                reaction_states: dict[tuple[str, str, str], tuple[int, bool, float]] = {}
                commons_id_to_talk_id: dict[str, str] = {}
                last_ts = created_at
                msg_idx = 0

                if msgs_file is not None and msgs_file.is_file():
                    try:
                        for line in msgs_file.read_text(encoding="utf-8", errors="replace").splitlines():
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                row = json.loads(line)
                            except ValueError:
                                continue
                            if not isinstance(row, dict):
                                continue
                            rec_type = str(row.get("record") or "message").strip().lower()
                            if rec_type in ("reaction", "reaction_removed"):
                                target_raw_id = str(row.get("message_id") or "").strip()
                                emoji = str(row.get("reaction") or "").strip()
                                r_sender = self._normalize_commons_actor(
                                    row.get("sender") or row.get("sender_id"),
                                    from_owner=bool(row.get("from_owner")),
                                )
                                r_active = (rec_type != "reaction_removed") and (row.get("active") is not False)
                                r_rev = int(row.get("reaction_rev") or 0)
                                r_ts = float(row.get("time") or row.get("ts") or now)
                                if target_raw_id and emoji and r_sender:
                                    rkey = (target_raw_id, emoji, r_sender)
                                    prev = reaction_states.get(rkey)
                                    if prev is None or r_rev >= prev[0]:
                                        reaction_states[rkey] = (r_rev, r_active, r_ts)
                                continue
                            if rec_type != "message":
                                continue

                            raw_id = str(row.get("id") or "").strip()
                            talk_msg_id = str(row.get("talk_msg_id") or "").strip()
                            if not talk_msg_id:
                                idem = str(row.get("idempotency_key") or "").strip()
                                if idem.startswith("talk:") and len(idem) > 5:
                                    talk_msg_id = idem[5:].strip()
                            if talk_msg_id:
                                mid = talk_msg_id
                            elif raw_id:
                                mid = f"m_commons_{slug}_{raw_id}"
                            else:
                                mid = f"m_commons_{slug}_{msg_idx}"
                            msg_idx += 1
                            if raw_id:
                                commons_id_to_talk_id[raw_id] = mid

                            from_owner = bool(row.get("from_owner"))
                            sender = self._normalize_commons_actor(
                                row.get("sender") or row.get("sender_id"),
                                from_owner=from_owner,
                            )
                            if sender and (not is_explicit or sender in members):
                                members.add(sender)
                            ts = float(row.get("time") or row.get("ts") or created_at)
                            last_ts = max(last_ts, ts)

                            raw_mentions = row.get("mentions") if isinstance(row.get("mentions"), list) else []
                            norm_mentions = [
                                self.bootstrap_admin_id if str(m).strip() == "owner" else str(m).strip()
                                for m in raw_mentions
                                if str(m).strip()
                            ]
                            raw_reply_to = str(row.get("reply_to") or row.get("reply_to_id") or "").strip() or None
                            reply_to_id = (
                                commons_id_to_talk_id.get(raw_reply_to, f"m_commons_{slug}_{raw_reply_to}")
                                if raw_reply_to
                                else None
                            )
                            parsed_msgs.append({
                                "msg_id": mid,
                                "raw_id": raw_id,
                                "sender_id": sender,
                                "text": str(row.get("text") or ""),
                                "mentions": norm_mentions,
                                "reply_to_id": reply_to_id,
                                "created_at": ts,
                            })
                            # Compacted logs may store inline reactions on the message row.
                            for inline_r in row.get("reactions") or ():
                                if not isinstance(inline_r, dict):
                                    continue
                                emoji = str(inline_r.get("reaction") or "").strip()
                                r_sender = self._normalize_commons_actor(inline_r.get("sender"))
                                r_ts = float(inline_r.get("time") or ts)
                                if raw_id and emoji and r_sender:
                                    rkey = (raw_id, emoji, r_sender)
                                    if rkey not in reaction_states:
                                        reaction_states[rkey] = (0, True, r_ts)
                    except OSError:
                        pass

                conn.execute(
                    "INSERT OR IGNORE INTO talk_threads "
                    "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                    "VALUES (?, 'group', NULL, ?, ?, ?, ?)",
                    (thread_id, title, creator_id, last_ts, created_at),
                )
                existing_thread = conn.execute(
                    "SELECT title, updated_ts FROM talk_threads WHERE thread_id = ?",
                    (thread_id,),
                ).fetchone()
                if existing_thread is not None:
                    cur_updated = float(existing_thread["updated_ts"] or 0.0)
                    new_updated = max(cur_updated, last_ts)
                    if new_updated > cur_updated + 1e-6:
                        conn.execute(
                            "UPDATE talk_threads SET updated_ts = ? WHERE thread_id = ?",
                            (new_updated, thread_id),
                        )

                for member_id in sorted(m for m in members if m):
                    role = "admin" if member_id == creator_id else "member"
                    conn.execute(
                        "INSERT OR IGNORE INTO talk_members "
                        "(thread_id, participant_id, role, joined_at) VALUES (?, ?, ?, ?)",
                        (thread_id, member_id, role, created_at),
                    )

                inserted_any = False
                for m in parsed_msgs:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO talk_messages "
                        "(msg_id, thread_id, sender_id, kind, text, reply_to_id, mentions_json, created_at) "
                        "VALUES (?, ?, ?, 'text', ?, ?, ?, ?)",
                        (
                            m["msg_id"],
                            thread_id,
                            m["sender_id"],
                            m["text"],
                            m["reply_to_id"],
                            json.dumps(m["mentions"], ensure_ascii=False),
                            m["created_at"],
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted_any = True
                        msg_seq = int(cur.lastrowid)
                        conn.execute(
                            "UPDATE talk_members SET last_read_msg_id = ?, last_read_seq = MAX(last_read_seq, ?) "
                            "WHERE thread_id = ? AND participant_id = ?",
                            (m["msg_id"], msg_seq, thread_id, m["sender_id"]),
                        )
                        for ment in m["mentions"]:
                            if ment.lower() == "all":
                                conn.execute(
                                    "UPDATE talk_members SET mention_me = 1 "
                                    "WHERE thread_id = ? AND participant_id != ? AND left_at IS NULL",
                                    (thread_id, m["sender_id"]),
                                )
                            elif ment != m["sender_id"]:
                                conn.execute(
                                    "UPDATE talk_members SET mention_me = 1 "
                                    "WHERE thread_id = ? AND participant_id = ? AND left_at IS NULL",
                                    (thread_id, ment),
                                )

                if inserted_any:
                    conn.execute(
                        "UPDATE talk_members SET hidden = 0 WHERE thread_id = ? AND left_at IS NULL",
                        (thread_id,),
                    )

                for (raw_mid, emoji, r_sender), (_rev, r_active, r_ts) in reaction_states.items():
                    target_mid = commons_id_to_talk_id.get(raw_mid)
                    if not target_mid:
                        continue
                    if r_active:
                        conn.execute(
                            "INSERT OR IGNORE INTO talk_reactions (msg_id, emoji, participant_id, created_at) "
                            "VALUES (?, ?, ?, ?)",
                            (target_mid, emoji, r_sender, r_ts),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM talk_reactions WHERE msg_id = ? AND emoji = ? AND participant_id = ?",
                            (target_mid, emoji, r_sender),
                        )

    def _import_commons_once(self) -> None:
        """Backward-compatible entry point delegating to continuous Commons room sync."""
        self._sync_commons_rooms(force=True)
