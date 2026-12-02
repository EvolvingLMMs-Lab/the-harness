"""An identity's chats: the main conversation, one chat per place it is connected to, and
the chats started with "New chat". Each is a folder of sessions/ with the record of what
happened there (events.jsonl, one JSON object a line, numbered) and meta.json:

    kind      main (the owner's private chat with it, whatever the channel), place (one
              environment: a group of a chat channel, a project folder, a browser, ...), new
              (one piece of work), earlier (a conversation of an earlier version: read only,
              continued as a new chat)
    place     the place a place chat belongs to, and `thing` inside it (a group of a channel)
    title     what the list shows
    unread    records since the owner last opened it (the list marks it)
    waiting   what it waits for ("desktop": a single-body environment another chat uses;
              "approval"), or null
    pinned    kept on top of the list, under the main conversation
    model     the model list's entry this chat uses instead of the identity's, or null;
              effort: its reasoning effort for this chat, or null
    pruned_before   records older than this were dropped (agent.keep_days): what points
              back at them shows as expired
    archived  out of the list until it is taken back (it still records what happens)

The record is the chat's whole history: what was said, events of its place, the tree's
reactions, actions and their outcomes, model calls. Frontends read it by number
(read(after=N)) and all see the same life."""
import json
import mimetypes
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from harness.sdk import Problem, atomic_write
from .state import identifier, read, save

MAIN = "main"
KINDS = ("main", "place", "new", "earlier")
TITLE_SOURCES = ("default", "auto", "user")
DEFAULT_TITLES = ("", "New chat", "New conversation", "新对话")
# Records the list does not count as new for the owner (legacy export; unread/activity use whitelists below).
QUIET = {"model_request", "model_reply", "model_cancelled", "wake_queued", "compacted", "opened", "intention",
         "turn_started", "queue", "task_step", "checkpoint", "life", "dreamed", "deferred", "awake",
         "approval_answer", "queued", "action", "outcome", "reaction", "learned", "summary", "interrupted",
         "woken", "done"}
# Whitelist of user-facing records that mark a chat unread and represent real conversation activity.
_ALERT_EVENTS = frozenset({"reply", "reminder", "channel", "error", "asleep", "spending_limit"})
_SYSTEM_EVENT_KINDS = frozenset({"agent.reset", "folder.changed"})
# Events that prove at least one real user/autonomous turn occurred in a chat.
_TURN_EVENTS = frozenset({"user", "reply", "done", "turn_started"})
# The records a search of the chats reads: what was said.
SAID = ("user", "reply")


def outcome_fields(outcome: dict) -> dict:
    """An action's outcome (as a place gives it: end, result, reason {code, text, data}, ...)
    as the fields of an `outcome` record: its end, its result, its reason as the line the
    frontends show (the text, else the code), and the whole outcome under `outcome` (whose `seq`
    numbers the space's record, not the chat's)."""
    reason = outcome.get("reason")
    if isinstance(reason, dict):
        reason = reason.get("text") or reason.get("code")
    return {"end": outcome.get("end"),
            **({"result": outcome["result"]} if outcome.get("result") is not None else {}),
            **({"reason": reason} if reason else {}),
            "outcome": outcome}


def _counts_as_unread(event: str, data: dict, *, quiet: bool = False) -> bool:
    """Whether a newly appended record should mark the chat unread for the owner."""
    if quiet or data.get("from_owner"):
        return False
    if event in _ALERT_EVENTS:
        return True
    if event == "approval":
        # Cross-chat copies routed to MAIN carry in_chat; only the owning chat marks unread.
        return not data.get("in_chat")
    if event == "artifact":
        return bool(data.get("request_approval"))
    if event == "outcome":
        # Safety-layer refusals need owner attention (and cross-chat TUI notices); routine done/failed steps stay quiet.
        return data.get("end") == "refused"
    if event == "event":
        if str(data.get("kind") or "") in _SYSTEM_EVENT_KINDS:
            return False
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        return bool(str(payload.get("text") or "").strip()) or bool(data.get("addressed"))
    return False


def _counts_as_activity(event: str, data: dict, *, quiet: bool = False) -> bool:
    """Whether a record is a real conversation turn boundary that updates the chat's `updated` time."""
    if event == "user":
        return True
    return _counts_as_unread(event, data, quiet=quiet)


def _format_elapsed(seconds: float) -> str:
    """Compact objective relative elapsed label (pure clock delta, no cognitive heuristics)."""
    secs = max(0, int(seconds))
    if secs < 60:
        return "just now"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m ago"
    hours = mins // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


def _compact_preview(raw, limit: int = 120) -> str:
    """Single-line compact snippet for Inbox/sidebar thread previews."""
    text = str(raw or "").strip()
    if not text:
        return ""
    # Skip fenced-code markers and heading prefixes on the first readable line.
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("```")]
    joined = " ".join(lines) if lines else text
    joined = re.sub(r"^[#>*\-\s]+", "", joined).strip()
    joined = " ".join(joined.split())
    if len(joined) > limit:
        return joined[: max(1, limit - 1)].rstrip() + "…"
    return joined


def _preview_text(event: str, data: dict) -> str:
    """Short user-facing preview text derived from a chat record, or empty string."""
    if data.get("in_chat"):
        return ""
    if event in ("reply", "user"):
        return _compact_preview(data.get("text"))
    if event == "artifact":
        return _compact_preview(data.get("title") or data.get("name"))
    if event == "error" and data.get("job"):
        return _compact_preview(data.get("error"))
    if event == "approval" and data.get("state") == "waiting":
        return _compact_preview(data.get("what") or data.get("verb"))
    return ""


TITLE_LENGTH = 200
# Maximum length for a lightweight non-turn-taking message reaction token (e.g. emoji / short glyph).
REACTION_MAX_LEN = 16
# The largest file attached to a message.
ATTACHMENT_BYTES = 20 * 1024 * 1024


class Chats:
    """The chats of one identity (its sessions/ folder)."""

    def __init__(self, identity):
        self.identity = identity
        self.root = identity.directory / "sessions"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._cond = threading.Condition()
        self._version = 0
        self._seq = {}
        self._legacy_updated = {}
        self._legacy_preview = {}
        self.ensure(MAIN, kind="main", title="Main conversation")

    def notify(self) -> int:
        """Wake SSE subscribers waiting on chat updates (records, live chunks, queue changes)."""
        with self._cond:
            self._version += 1
            self._cond.notify_all()
            return self._version

    def wait_change(self, seen: int, timeout: float = 15.0) -> int:
        """Block until the chat version advances beyond `seen`, or `timeout` elapses."""
        with self._cond:
            if self._version == seen:
                self._cond.wait(timeout=timeout)
            return self._version

    # Which chats there are.

    def folder(self, chat) -> Path:
        return self.root / identifier(chat)

    def _normalize_title_source(self, chat, meta: dict) -> dict:
        if meta.get("title_source") not in TITLE_SOURCES:
            is_default = meta.get("kind") == "new" and str(meta.get("title") or "").strip() in (*DEFAULT_TITLES, chat)
            meta = {**meta, "title_source": "default" if is_default else "user"}
        return meta

    def _recover_meta(self, chat, folder: Path, *, kind=None, title=None, place=None, thing=None) -> dict:
        """Reconstruct usable metadata when meta.json is missing or was zero-filled/corrupted
        by a sudden crash, without losing the chat or breaking the conversation list."""
        first_text, first_time = "", None
        events_path = folder / "events.jsonl"
        if events_path.exists():
            try:
                for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    if first_time is None and isinstance(row.get("time"), (int, float)):
                        first_time = float(row["time"])
                    if not first_text and row.get("event") == "user":
                        text = " ".join(str(row.get("text") or "").split())
                        if text:
                            first_text = text[:60]
                            break
            except OSError:
                pass
        if not first_text and (folder / "state.json").exists():
            state = read(folder / "state.json", {}, recover=True)
            if isinstance(state, dict):
                raw = next((m.get("content") for m in state.get("messages") or ()
                            if isinstance(m, dict) and m.get("role") == "user"), "")
                first_text = " ".join(str(raw or "").split())[:60]
        try:
            mtime = folder.stat().st_mtime
        except OSError:
            mtime = time.time()
        inferred_kind = kind or (
            "main" if chat == MAIN else ("new" if events_path.exists() or str(chat).startswith("chat-") else "earlier")
        )
        inferred_title = title or ("Main conversation" if chat == MAIN else (first_text or chat))
        return {"kind": inferred_kind, "title": inferred_title, "title_source": "auto" if first_text else "user",
                "place": place, "thing": thing, "created": first_time if first_time is not None else mtime,
                "unread": 0, "waiting": None}

    def meta(self, chat) -> dict:
        with self._lock:
            folder = self.folder(chat)
            meta_path = folder / "meta.json"
            if meta_path.exists():
                meta = read(meta_path, None, recover=True)
                if not isinstance(meta, dict):
                    meta = self._recover_meta(chat, folder)
            else:
                # A conversation of an earlier version (state.json, no meta): read only.
                meta = self._recover_meta(chat, folder, kind="earlier")
            return self._normalize_title_source(chat, meta)

    def ensure(self, chat, *, kind, title, place=None, thing=None, title_source=None) -> dict:
        """The chat `chat`, made with this kind, title and place when it is not there yet."""
        if kind not in KINDS:
            raise ValueError(f"a chat's kind is one of {', '.join(KINDS)}")
        with self._lock:
            folder = self.folder(chat)
            path = folder / "meta.json"
            if path.exists():
                existing = read(path, None, recover=True)
                if isinstance(existing, dict):
                    return self._normalize_title_source(chat, existing)
                recovered = self._recover_meta(chat, folder, kind=kind, title=title, place=place, thing=thing)
                save(path, recovered)
                return self._normalize_title_source(chat, recovered)
            folder.mkdir(parents=True, exist_ok=True)
            if title_source not in TITLE_SOURCES:
                title_source = "default" if (kind == "new" and str(title or "").strip() in DEFAULT_TITLES) else "user"
            now = time.time()
            meta = {"kind": kind, "title": title, "title_source": title_source, "place": place, "thing": thing,
                    "created": now, "updated": now, "unread": 0, "waiting": None}
            save(path, meta)
            return meta

    def new(self, title="New chat", *, title_source=None) -> str:
        """A chat for one piece of work, kept in the list afterwards. Where it works (a place
        the owner connected, or an isolated copy of a project) is given to it afterwards
        (Life.work_in)."""
        chat = "chat-" + uuid.uuid4().hex[:10]
        src = title_source if title_source in TITLE_SOURCES else (
            "default" if str(title or "").strip() in DEFAULT_TITLES else "user"
        )
        self.ensure(chat, kind="new", title=title or "New chat", title_source=src)
        return chat

    def update(self, chat, **values) -> dict:
        with self._lock:
            meta = self.meta(chat)
            meta.update(values)
            save(self.folder(chat) / "meta.json", meta)
            return meta

    def ids(self) -> list:
        return sorted(path.name for path in self.root.iterdir() if path.is_dir()
                      and ((path / "meta.json").exists() or (path / "state.json").exists()))

    def has_started(self, chat) -> bool:
        """Whether `chat` has started (at least one user/assistant turn recorded or locked)."""
        meta = self.meta(chat)
        if meta.get("kind") != "new":
            return False
        if meta.get("workspace_locked"):
            return True
        path = self.folder(chat) / "events.jsonl"
        if not path.exists():
            return False
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                if '"event": "user"' in line or '"event": "reply"' in line or '"event": "turn_started"' in line:
                    return True
                try:
                    ev = json.loads(line).get("event")
                except ValueError:
                    continue
                if ev in ("user", "reply", "turn_started", "action"):
                    return True
        except OSError:
            return False
        return False

    def listing(self, busy=(), *, pending_approvals=(), archived=False, q=None) -> list:
        """The list: the main conversation first, then the pinned, then by the last record,
        newest first. Without `archived` the chats that are not archived, with it the
        archived ones. `q`: only chats whose title or whose words (what the owner or it
        said) hold that text, each with the place it was found (`match`)."""
        wanted = str(q or "").strip().casefold()
        approval_counts: dict[str, int] = {}
        approval_preview: dict[str, str] = {}
        for item in pending_approvals or ():
            cid = item.get("chat") if isinstance(item, dict) else None
            if not cid:
                continue
            approval_counts[cid] = approval_counts.get(cid, 0) + 1
            if cid not in approval_preview:
                approval_preview[cid] = _compact_preview(item.get("what") or item.get("verb") or "")
        rows = []
        for chat in self.ids():
            meta = self.meta(chat)
            if bool(meta.get("archived")) != bool(archived):
                continue
            match = None
            if wanted:
                match = self._match(chat, meta, wanted)
                if match is None:
                    continue
            created = float(meta.get("created") or 0)
            updated = self._activity_time(chat, meta)
            acount = approval_counts.get(chat, 0)
            waiting = "approval" if acount > 0 else meta.get("waiting")
            preview = approval_preview.get(chat) or self._last_preview(chat, meta)
            rows.append({"chat": chat, "kind": meta.get("kind"), "title": meta.get("title") or chat,
                         "title_source": meta.get("title_source") or "user",
                         "place": meta.get("place"), "thing": meta.get("thing"),
                         "created": created, "updated": updated,
                         "unread": int(meta.get("unread") or 0), "waiting": waiting,
                         "approval_count": acount,
                         "preview": preview,
                         "needs_plan_approval": bool(meta.get("needs_plan_approval")),
                         "last_error": meta.get("last_error") or None,
                         "busy": chat in busy, "pinned": bool(meta.get("pinned")), "model": meta.get("model"),
                         "effort": meta.get("effort"),
                         "model_options": dict(meta["model_options"]) if isinstance(meta.get("model_options"), dict) and meta.get("model_options") else None,
                         "mode": meta.get("mode"),
                         # where a chat the owner started works: `place`, and for an isolated copy
                         # of a project its folder and branch
                         "isolation": meta.get("isolation"), "folder": (meta.get("copy") or {}).get("folder"),
                         "branch": (meta.get("copy") or {}).get("branch"),
                         "base_branch": (meta.get("copy") or {}).get("base_branch"),
                         "worktree_managed": (meta.get("copy") or {}).get("managed", True) if meta.get("isolation") == "worktree" else None,
                         "workspace_locked": self.has_started(chat),
                         "has_turns": bool(meta.get("has_turns")) or (self.folder(chat) / "state.json").exists(),
                         "archived": bool(meta.get("archived")), **({"match": match} if match is not None else {})})
        rows.sort(key=lambda row: (row["chat"] != MAIN, not row["pinned"], -row["updated"]))
        return rows

    def _last_message_info(self, chat: str) -> tuple[str | None, float | None, str]:
        """Scan the tail of `chat`'s events.jsonl for the latest visible conversational
        message (`user`, `reply`, or text-bearing `event`) and return
        `(last_speaker, last_message_at, preview)`."""
        events = self.folder(chat) / "events.jsonl"
        if not events.exists():
            return (None, None, "")
        try:
            st = events.stat()
            with events.open("rb") as fh:
                if st.st_size > 32768:
                    fh.seek(st.st_size - 32768)
                chunk = fh.read().decode("utf-8", errors="replace")
        except OSError:
            return (None, None, "")
        for line in reversed(chunk.splitlines()):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            ev = str(row.get("event") or "")
            ts = row.get("time")
            ts_val = float(ts) if isinstance(ts, (int, float)) else None
            if ev == "reply":
                text = _compact_preview(row.get("text"))
                if text:
                    return ("me", ts_val, text)
            elif ev == "user":
                text = _compact_preview(row.get("text"))
                if text:
                    who = str(row.get("sender") or row.get("name") or ("owner" if row.get("from_owner") else "participant")).strip()
                    return (who, ts_val, text)
            elif ev == "event":
                data = row.get("data") if isinstance(row.get("data"), dict) else {}
                text = _compact_preview(data.get("text"))
                if text:
                    who = "me" if row.get("own") else str(data.get("name") or data.get("from") or "participant").strip()
                    return (who, ts_val, text)
        return (None, None, "")

    def recent_snapshot(self, limit: int = 8, *, now: float | None = None, exclude: str | None = None) -> list[dict]:
        """Isomorphic, objective snapshot of recently active non-archived conversations
        across all spaces (main, project chats, shared groups) with zero relationship
        special-case fields."""
        t = time.time() if now is None else float(now)
        rows: list[dict] = []
        for chat in self.ids():
            if exclude and chat == exclude:
                continue
            meta = self.meta(chat)
            if meta.get("archived"):
                continue
            kind = str(meta.get("kind") or "new")
            if kind == "earlier":
                continue
            speaker, msg_ts, msg_preview = self._last_message_info(chat)
            activity_ts = msg_ts if msg_ts is not None else self._activity_time(chat, meta)
            preview = msg_preview or self._last_preview(chat, meta)
            if speaker is None and not preview and not meta.get("has_turns"):
                continue
            shared = False if chat == MAIN else bool(meta.get("thing") and not str(meta["thing"]).startswith("private:"))
            rows.append({
                "chat": chat,
                "title": str(meta.get("title") or chat),
                "kind": kind,
                "shared": shared,
                "last_speaker": speaker,
                "last_message_at": activity_ts,
                "elapsed": _format_elapsed(max(0.0, t - activity_ts)) if activity_ts > 0 else "",
                "unread": int(meta.get("unread") or 0),
                "preview": preview,
            })
        rows.sort(key=lambda r: -float(r.get("last_message_at") or 0.0))
        return rows[: max(0, int(limit))]

    def _match(self, chat, meta, wanted) -> str | None:
        """Where `wanted` (casefolded) is found in the chat: its title, else the words around
        the last place it was said; None when it is nowhere."""
        title = str(meta.get("title") or chat)
        if wanted in title.casefold():
            return title
        path = self.folder(chat) / "events.jsonl"
        if not path.exists():
            return None
        found = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if wanted not in line.casefold():
                continue  # most lines: not parsed at all
            try:
                row = json.loads(line)
            except ValueError:
                continue
            text = str(row.get("text") or "")
            at = text.casefold().find(wanted)
            if row.get("event") in SAID and at >= 0:
                start = max(0, at - 40)
                found = ("…" if start else "") + " ".join(text[start:at + len(wanted) + 80].split())
        return found

    # What the owner does to a chat in the list.

    def rename(self, chat, title) -> dict:
        title = " ".join(str(title or "").split())
        if not title:
            raise Problem("a chat needs a title", "give the new title", code="no_title")
        updated = self.update(self._known(chat), title=title[:TITLE_LENGTH], title_source="user", title_fallback=False)
        self.notify()
        return updated

    def set_auto_title(self, chat, title, *, fallback: bool = False) -> bool:
        """Atomically apply an automatic title.

        - A rule-based fallback title (`fallback=True`) applies only while `title_source == 'default'`.
        - A model-generated title (`fallback=False`) applies while `title_source == 'default'` OR
          when upgrading a temporary fallback title (`title_source == 'auto'` and `title_fallback=True`).
        - Manual user titles (`title_source == 'user'`) and existing model titles are never overwritten.
        """
        clean = " ".join(str(title or "").split())[:TITLE_LENGTH]
        if not clean:
            return False
        with self._lock:
            if not chat or chat not in self.ids():
                return False
            meta = self.meta(chat)
            src = meta.get("title_source")
            can_upgrade = (not fallback) and src == "auto" and bool(meta.get("title_fallback"))
            if src != "default" and not can_upgrade:
                return False
            meta["title"] = clean
            meta["title_source"] = "auto"
            if fallback:
                meta["title_fallback"] = True
            else:
                meta.pop("title_fallback", None)
            save(self.folder(chat) / "meta.json", meta)
            self.notify()
            return True

    def pin(self, chat, on=True) -> dict:
        return self.update(self._known(chat), pinned=bool(on))

    def archive(self, chat, on=True) -> dict:
        if on and self._known(chat) == MAIN:
            raise Problem("the main conversation cannot be archived", "it is where you and it talk; other chats "
                          "can be archived", code="main_chat")
        return self.update(self._known(chat), archived=bool(on))

    def delete(self, chat) -> None:
        """Remove the chat and its record. The caller knows that nothing runs in it."""
        if self._known(chat) == MAIN:
            raise Problem("the main conversation cannot be deleted", "it is where you and it talk; other chats "
                          "can be deleted", code="main_chat")
        with self._lock:
            shutil.rmtree(self.folder(chat))
            self._seq.pop(chat, None)

    def _known(self, chat) -> str:
        if not chat or chat not in self.ids():
            raise Problem(f"no chat {chat!r}", "the chats are listed by the-harness sessions", code="no_chat")
        return chat

    def find(self, place, thing=None):
        """The chat of `place` (and `thing` inside it), or None."""
        for chat in self.ids():
            meta = self.meta(chat)
            if meta.get("kind") == "place" and meta.get("place") == place and meta.get("thing") == thing:
                return chat
        return None

    # The record.

    def together(self):
        """Held while several things are written or read as one step (a reply's record with
        the end of the reply shown growing; the records read with what is being written)."""
        return self._lock

    def _next(self, chat) -> int:
        self._last(chat)
        self._seq[chat] += 1
        return self._seq[chat]

    def _last(self, chat) -> int:
        """The number of the chat's last record (read from its file once)."""
        if chat not in self._seq:
            path = self.folder(chat) / "events.jsonl"
            last = 0
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    try:
                        last = max(last, int(json.loads(line).get("seq") or 0))
                    except ValueError:
                        last += 1
            # Numbers go on after records that were dropped for their age.
            self._seq[chat] = max(last, int(self.meta(chat).get("seq") or 0))
        return self._seq[chat]

    def _activity_time(self, chat, meta: dict) -> float:
        """Last real conversation activity timestamp (never bumped by intermediate steps/bookkeeping)."""
        raw_updated = meta.get("updated")
        if isinstance(raw_updated, (int, float)) and raw_updated > 0:
            return float(raw_updated)
        fallback = float(meta.get("created") or 0)
        events = self.folder(chat) / "events.jsonl"
        if not events.exists():
            return fallback
        try:
            st = events.stat()
            cache_key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return fallback
        cached = self._legacy_updated.get(chat)
        if cached and cached[0] == cache_key:
            return cached[1]
        last = fallback
        try:
            for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if _counts_as_activity(str(row.get("event") or ""), row, quiet=bool(row.get("quiet"))):
                    t = row.get("time")
                    if isinstance(t, (int, float)):
                        last = float(t)
        except OSError:
            return fallback
        self._legacy_updated[chat] = (cache_key, last)
        return last

    def _last_preview(self, chat, meta: dict) -> str:
        """Latest compact preview snippet for Inbox rows (O(1) from meta, mtime-cached tail fallback)."""
        saved = meta.get("preview")
        if isinstance(saved, str) and saved.strip():
            return saved
        events = self.folder(chat) / "events.jsonl"
        if not events.exists():
            return ""
        try:
            st = events.stat()
            cache_key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return ""
        cached = self._legacy_preview.get(chat)
        if cached and cached[0] == cache_key:
            return cached[1]
        found = ""
        try:
            with events.open("rb") as fh:
                size = st.st_size
                if size > 32768:
                    fh.seek(size - 32768)
                chunk = fh.read().decode("utf-8", errors="replace")
            for line in reversed(chunk.splitlines()):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                snippet = _preview_text(str(row.get("event") or ""), row)
                if snippet:
                    found = snippet
                    break
        except OSError:
            return ""
        self._legacy_preview[chat] = (cache_key, found)
        return found

    def record(self, chat, event, *, quiet=False, **data) -> dict:
        """Append one record to the chat (numbered) and mark it for the list."""
        with self._lock:
            now = time.time()
            row = {"seq": self._next(chat), "event": event, "time": now, **data}
            folder = self.folder(chat)
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            inc_unread = _counts_as_unread(event, data, quiet=quiet)
            bump_updated = _counts_as_activity(event, data, quiet=quiet)
            mark_turns = event in _TURN_EVENTS
            preview = _preview_text(event, data)
            plan_flag = True if (event == "artifact" and data.get("request_approval")) else (
                False if event in ("user", "approval_answer") else None
            )
            err_val = _compact_preview(data.get("error"), 140) if (event == "error" and data.get("job")) else (
                "" if event in ("user", "reply") else None
            )
            if inc_unread or bump_updated or mark_turns or preview or plan_flag is not None or err_val is not None:
                meta = self.meta(chat)
                need_turns = mark_turns and not meta.get("has_turns")
                need_preview = bool(preview) and meta.get("preview") != preview
                need_plan = plan_flag is not None and bool(meta.get("needs_plan_approval")) != plan_flag
                need_err = (err_val is not None) and ((meta.get("last_error") or "") != err_val)
                if inc_unread or bump_updated or need_turns or need_preview or need_plan or need_err:
                    changed = {**meta}
                    if inc_unread:
                        changed["unread"] = int(meta.get("unread") or 0) + 1
                        changed["last_unread_seq"] = row["seq"]
                    if bump_updated:
                        changed["updated"] = now
                        self._legacy_updated.pop(chat, None)
                    if need_turns:
                        changed["has_turns"] = True
                    if need_preview:
                        changed["preview"] = preview
                        self._legacy_preview.pop(chat, None)
                    if need_plan:
                        changed["needs_plan_approval"] = plan_flag
                    if need_err:
                        changed["last_error"] = err_val or None
                    save(folder / "meta.json", changed)
            self.notify()
            return row

    def react(self, chat, reaction: str, *, target_seq: int | None = None,
              sender: str = "", from_owner: bool = False) -> dict:
        """Attach a lightweight non-turn-taking reaction onto a message (`user` or `reply`).
        If `target_seq` is omitted, targets the latest visible message in `chat`."""
        token = " ".join(str(reaction or "").split()).strip()
        if not token:
            raise ValueError("reaction must be non-empty")
        if len(token) > REACTION_MAX_LEN:
            raise ValueError(f"reaction must be at most {REACTION_MAX_LEN} characters")
        rows = self.read(chat, limit=None)
        messages = [r for r in rows if r.get("event") in ("user", "reply")]
        if not messages:
            raise ValueError("no message in this conversation to react to")
        if target_seq is None:
            resolved_seq = int(messages[-1]["seq"])
        else:
            try:
                resolved_seq = int(target_seq)
            except (TypeError, ValueError):
                raise ValueError("target_seq must be an integer message sequence number") from None
            if not any(int(r.get("seq") or 0) == resolved_seq for r in messages):
                raise ValueError(f"no message with seq {resolved_seq} in this conversation")
        who = str(sender or ("owner" if from_owner else "agent")).strip()[:80]
        return self.record(
            chat,
            "msg_reaction",
            quiet=True,
            target_seq=resolved_seq,
            reaction=token,
            sender=who,
            from_owner=bool(from_owner),
        )

    def read(self, chat, after=0, limit=500, *, slim=False) -> list:
        path = self.folder(chat) / "events.jsonl"
        if not path.exists():
            return []
        rows = []
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a line cut off by a crash
            row.setdefault("seq", number)
            if row["seq"] > after:
                if slim and row.get("event") in ("model_request", "model_reply"):
                    row = {"seq": row["seq"], "event": row["event"],
                           **({"time": row["time"]} if "time" in row else {})}
                rows.append(row)
        result = rows if (limit is None or limit <= 0) else rows[-limit:]
        # Attach separate checkpoint records onto matching user rows present in this window,
        # and msg_reaction records onto matching user/reply message rows.
        users_by_seq = {row["seq"]: row for row in result if row.get("event") == "user"}
        msgs_by_seq = {row["seq"]: row for row in result if row.get("event") in ("user", "reply")}
        for row in result:
            ev = row.get("event")
            if ev == "checkpoint" and row.get("target_seq") in users_by_seq and row.get("checkpoint"):
                users_by_seq[row["target_seq"]]["checkpoint"] = row["checkpoint"]
            elif ev == "msg_reaction" and row.get("target_seq") in msgs_by_seq and row.get("reaction"):
                bucket = msgs_by_seq[row["target_seq"]].setdefault("reactions", [])
                bucket.append({
                    "seq": row["seq"],
                    "reaction": row["reaction"],
                    "sender": row.get("sender") or "",
                    "from_owner": bool(row.get("from_owner")),
                    "time": row.get("time"),
                })
        return result

    def prune(self, chat, before) -> int:
        """Drop the chat's records older than `before` (seconds): how many went. Their
        numbers are not given again, and the chat remembers up to when it was pruned."""
        path = self.folder(chat) / "events.jsonl"
        if not path.exists():
            return 0
        with self._lock:
            kept, dropped, last = [], 0, 0
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                last = max(last, int(row.get("seq") or 0))
                if float(row.get("time") or 0) < before:
                    dropped += 1
                else:
                    kept.append(line)
            if dropped:
                atomic_write(path, "".join(line + "\n" for line in kept))
                self.update(chat, pruned_before=before, seq=max(last, self._seq.get(chat, 0)))
            return dropped

    def expired(self, chat, time) -> bool:
        """Whether the chat's record of that time is gone: the chat is, or it was pruned past it."""
        if not chat or chat not in self.ids():
            return True
        return float(time or 0) < float(self.meta(chat).get("pruned_before") or 0)

    # Files the owner attached to a message of the chat.

    def attach(self, chat, name, content: bytes, kind="") -> dict:
        """Keep a file for a message of `chat` (its files/ folder): {id, name, mime, size, type, url}."""
        name = Path(str(name or "file")).name[:120] or "file"
        if len(content) > ATTACHMENT_BYTES:
            raise Problem(f"{name} is larger than the {ATTACHMENT_BYTES // (1024 * 1024)} MB an attachment may be",
                          "attach a smaller file, or put it in a folder the agent works in", code="too_large")
        chat_id = self._known(chat)
        identifier = "f" + uuid.uuid4().hex[:10]
        folder = self.folder(chat_id) / "files"
        folder.mkdir(parents=True, exist_ok=True)
        file = f"{identifier}-{name}"
        (folder / file).write_bytes(content)
        raw_kind = str(kind or "").split(";")[0].strip().lower()
        guessed, _ = mimetypes.guess_type(name)
        mime = raw_kind if (raw_kind and raw_kind != "application/octet-stream") else (guessed or raw_kind or "application/octet-stream")
        url = f"/api/app/attachments/{quote(identifier, safe='')}?identity={quote(self.identity.id, safe='')}&chat={quote(chat_id, safe='')}"
        row = {"id": identifier, "name": name, "size": len(content), "mime": mime, "type": mime,
               "url": url, "file": file, "time": time.time()}
        with self._lock:
            rows = read(folder / "index.json", [])
            save(folder / "index.json", [*rows, row])
        return row

    def attachments(self, chat, ids) -> list:
        """The rows of the attachments `ids` of `chat`; a Problem names one that is not there."""
        rows = {row["id"]: row for row in read(self.folder(chat) / "files" / "index.json", [])}
        missing = [identifier for identifier in ids if identifier not in rows]
        if missing:
            raise Problem(f"no attachment {missing[0]} in this chat", "attach the file again", code="no_attachment")
        return [rows[identifier] for identifier in ids]

    def _has_unread_after(self, chat, through: int, meta: dict) -> bool:
        """True iff any unread-worthy record exists after `through` (quiet background wakes/steps never block read)."""
        saved = meta.get("last_unread_seq")
        if isinstance(saved, int) and saved > 0:
            return saved > through
        if self._last(chat) <= through:
            return False
        path = self.folder(chat) / "events.jsonl"
        if not path.exists():
            return False
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and int(row.get("seq") or 0) > through:
                    if _counts_as_unread(str(row.get("event") or ""), row, quiet=bool(row.get("quiet"))):
                        return True
        except OSError:
            return False
        return False

    def opened(self, chat, through=None) -> None:
        """The owner looked at it: clear unread count and acknowledged failure alert. With
        `through`, the last record shown: an unread-worthy record written after it is not seen yet,
        and the chat stays unread until it is."""
        with self._lock:
            meta = self.meta(chat)
            if not meta.get("unread") and not meta.get("last_error"):
                return
            if through is not None and self._has_unread_after(chat, int(through), meta):
                return
            meta["unread"] = 0
            meta["last_error"] = None
            save(self.folder(chat) / "meta.json", meta)
        self.notify()

    def rewind(self, chat, seq: int) -> dict:
        """Truncate `chat`'s transcript and model context to strictly before record `seq`.
        Returns {chat, rewound_to, text, checkpoint, records} so the UI can put the
        rewound message back in the composer and optionally restore its git checkpoint."""
        target_seq = int(seq)
        with self._lock:
            folder = self.folder(self._known(chat))
            path = folder / "events.jsonl"
            if not path.exists():
                raise Problem(f"no record #{target_seq} in this chat", "there is nothing to rewind", code="no_record")
            kept_lines, kept_rows, target, checkpoint = [], [], None, None
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                row.setdefault("seq", number)
                seq_num = int(row["seq"])
                if target is None:
                    if seq_num == target_seq:
                        target = row
                        checkpoint = row.get("checkpoint")
                    elif seq_num < target_seq:
                        kept_lines.append(line)
                        kept_rows.append(row)
                elif checkpoint is None and row.get("event") == "checkpoint" and row.get("target_seq") == target_seq:
                    checkpoint = row.get("checkpoint")
                    break
            if target is None:
                raise Problem(f"no record #{target_seq} in this chat", "pick an earlier message to rewind to", code="no_record")
            atomic_write(path, "".join(line + "\n" for line in kept_lines))
            # Synchronize Session's state.json context so the model forgets everything from `seq` onwards
            state_path = folder / "state.json"
            if state_path.exists():
                state = read(state_path, None)
                if isinstance(state, dict) and isinstance(state.get("messages"), list):
                    msg_idx = target.get("msg_index")
                    if isinstance(msg_idx, int) and 0 <= msg_idx <= len(state["messages"]):
                        state["messages"] = state["messages"][:msg_idx]
                    else:
                        # Fallback for older records without msg_index: trim from matching user message
                        kept_users = sum(1 for r in kept_rows if r.get("event") == "user")
                        seen_u, cut = 0, 0
                        for idx, msg in enumerate(state["messages"]):
                            if msg.get("role") == "user":
                                if seen_u >= kept_users:
                                    cut = idx
                                    break
                                seen_u += 1
                            cut = idx + 1
                        state["messages"] = state["messages"][:cut]
                    state["pending"] = None
                    save(state_path, state)
            last_updated = float(self.meta(chat).get("created") or 0)
            last_preview = ""
            needs_plan = False
            for row in kept_rows:
                ev = str(row.get("event") or "")
                if _counts_as_activity(ev, row, quiet=bool(row.get("quiet"))):
                    t = row.get("time")
                    if isinstance(t, (int, float)):
                        last_updated = float(t)
                snip = _preview_text(ev, row)
                if snip:
                    last_preview = snip
                if ev == "artifact" and row.get("request_approval"):
                    needs_plan = True
                elif ev in ("user", "approval_answer"):
                    needs_plan = False
            self._legacy_updated.pop(chat, None)
            self._legacy_preview.pop(chat, None)
            self.update(chat, unread=0, updated=last_updated, preview=last_preview,
                        last_error=None, needs_plan_approval=needs_plan)
            self.notify()
            return {"chat": chat, "rewound_to": target_seq, "text": target.get("text") or "",
                    "checkpoint": checkpoint, "records": kept_rows}


def write_meta(path, meta) -> None:
    atomic_write(path, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
