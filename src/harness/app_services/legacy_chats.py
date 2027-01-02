"""Lossless compatibility adapter for legacy `agents/<partner_id>/sessions/chats.db`
and `<data>/commons/rooms/` historical data.

Guarantees:
- Never mutates or degrades existing `sessions/chats.db` tables or schemas.
- Filters out internal `QUIET` trace rows (`model_request`, `task_step`, `turn_started`,
  `compacted`, etc.) and never reads `state.json`.
- Maps `chat == "main"` onto the canonical unordered DM pair key `dm:<lo>:<hi>`
  between `(bootstrap_admin_id, partner_id)` so legacy DMs and newly initiated
  `POST /api/talk/dm` threads never duplicate.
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
    """Discovers and projects existing `agents/*/sessions/chats.db` and `<data>/commons/`."""

    def __init__(
        self,
        root: Path,
        db: PlatformDB,
        *,
        bootstrap_admin_id: str,
        agents_root: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._agents_root = Path(agents_root).resolve() if agents_root is not None else (self.root / "agents")
        self.db = db
        self.bootstrap_admin_id = str(bootstrap_admin_id)
        self._commons_imported = False

    def chats_db_path(self, partner_id: str) -> Path:
        return self._agents_root / str(partner_id) / "sessions" / "chats.db"

    def sync_legacy_threads(self) -> None:
        """Scan `<agents_root>/*/sessions/chats.db` and register stable rows in `talk_threads`."""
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
        if not self._commons_imported:
            self._import_commons_once()
            self._commons_imported = True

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

            if event == "event":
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
            elif event == "reply":
                text = str(data.get("text") or "")
                if not text:
                    continue
                sender_id = partner_id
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

    def _import_commons_once(self) -> None:
        """One-time lossless import of `<data>/commons/rooms/` historical group rooms."""
        if self.db.meta_get("migrated_commons") == "1":
            return
        commons_dir = self.root / "commons"
        rooms_dir = commons_dir / "rooms"
        if not rooms_dir.is_dir():
            self.db.meta_set("migrated_commons", "1")
            return

        now = self.db.now()
        with self.db.transaction() as conn:
            for room_folder in sorted(rooms_dir.iterdir()):
                if not room_folder.is_dir() or room_folder.name.startswith("."):
                    continue
                slug = room_folder.name
                meta_file = room_folder / "room.json"
                meta: dict[str, Any] = {}
                if meta_file.is_file():
                    try:
                        loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            meta = loaded
                    except (OSError, ValueError):
                        meta = {}
                thread_id = f"th_commons_{slug}"
                title = str(meta.get("title") or slug)
                creator_id = str(meta.get("created_by") or self.bootstrap_admin_id)
                created_at = float(meta.get("created_at") or now)
                members = set(meta.get("members") or ())
                members.add(creator_id)
                members.add(self.bootstrap_admin_id)

                msgs_file = room_folder / "messages.jsonl"
                parsed_msgs: list[dict[str, Any]] = []
                last_ts = created_at
                if msgs_file.is_file():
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
                            sender = str(row.get("sender") or row.get("sender_id") or "").strip()
                            if sender:
                                members.add(sender)
                            ts = float(row.get("time") or row.get("ts") or now)
                            last_ts = max(last_ts, ts)
                            parsed_msgs.append(row)
                    except OSError:
                        pass

                conn.execute(
                    "INSERT OR IGNORE INTO talk_threads "
                    "(thread_id, thread_type, dm_pair_key, title, creator_id, updated_ts, created_at) "
                    "VALUES (?, 'group', NULL, ?, ?, ?, ?)",
                    (thread_id, title, creator_id, last_ts, created_at),
                )
                for member_id in sorted(m for m in members if m):
                    role = "admin" if member_id == creator_id else "member"
                    conn.execute(
                        "INSERT OR IGNORE INTO talk_members "
                        "(thread_id, participant_id, role, joined_at) VALUES (?, ?, ?, ?)",
                        (thread_id, member_id, role, created_at),
                    )
                for idx, m in enumerate(parsed_msgs):
                    mid = str(m.get("id") or f"m_commons_{slug}_{idx}")
                    sender = str(m.get("sender") or m.get("sender_id") or self.bootstrap_admin_id)
                    text = str(m.get("text") or "")
                    ts = float(m.get("time") or m.get("ts") or created_at)
                    conn.execute(
                        "INSERT OR IGNORE INTO talk_messages "
                        "(msg_id, thread_id, sender_id, kind, text, created_at) "
                        "VALUES (?, ?, ?, 'text', ?, ?)",
                        (mid, thread_id, sender, text, ts),
                    )
        self.db.meta_set("migrated_commons", "1")
