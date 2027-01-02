"""The terminal chat on an agent identity's chats (the agent package's /api/agent routes on the
session host), so the terminal shows the same life as the app, the command line and Python:

    AgentChat       one chat of the identity shaped as the chat's conversation: records(stop)
                    follows its record, say() says into the identity's one queue, confirm()
                    answers an approval. Notices about its other chats come as "notice" records:
                    printed as lines starting with "—", never written into this chat's record.
                    What the host's conversation control gives (control.py) comes as records of
                    its own: "live_now" (the reply while it is written), "queue_now" (what waits).
    lines(record)   a record as styled lines (actions, the five outcomes, events, what it learned)
    details(records) the same records in full, for the transcript viewer

Its full-screen views are modules of their own: calendar.py, usage.py, connectors.py,
library.py, settings.py.

Fixed text is English; what was said is shown as it was said."""
import base64
from http.client import IncompleteRead
import json
import mimetypes
from pathlib import Path
import queue as queue_mod
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode

from ..core import format as formats
from ..core.http import Preempted, RequestCancellation, open_url, read_sse
from ..host.client import _refused
from ..problems import Problem, lines as problem_lines
from . import control

# Records that are the life's own bookkeeping: not shown.
QUIET = {"queued", "wake_queued", "turn_started", "model_request", "model_reply", "model_cancelled",
         "opened", "intention", "action_result", "dreamed", "approval_answer", "queue", "checkpoint", "msg_reaction",
         "handoff_status"}
# The mark of each of the five outcomes (and a request waiting), and its colour.
MARKS = {"done": ("✓", "green"), "refused": ("⊘", "#ff8700"), "failed": ("✗", "red"), "unknown": ("?", "yellow"),
         "cancelled": ("–", "dim"), "waiting": ("●", "#ff8700"), "pending": ("●", "cyan")}
EVIDENCE = {"builtin": "built in", "owner": "added by owner", "proposed": "proposed", "own_test": "own test",
            "replayed": "replayed", "effective": "effective", "archived": "archived", "undone": "undone"}
# How many records of its history a chat shows when it is opened.
HISTORY = 40
# Seconds between two reads of the chat's record: POLL when nothing happens, FAST while it
# works, so that the reply being written grows as it is written.
POLL = 0.5
FAST = 0.25
LOOK = 2.0
SSE_TIMEOUT = 25.0
RETRY_SECONDS = 0.2
RETRY_LIMIT = 2.0
_UNSET = object()


class Client:
    """The identity's /api/agent routes on the host."""

    def __init__(self, host, identity: str):
        self.host, self.identity = host, identity

    def get(self, name, **query):
        given = {key: value for key, value in {"identity": self.identity, **query}.items() if value not in (None, "")}
        return self.host.get(f"/api/agent/{name}?{urlencode(given)}")

    def post(self, name, body=None):
        return self.host.post(f"/api/agent/{name}", {"identity": self.identity, **(body or {})})


class AgentChat:
    """One chat of an identity, as the terminal chat's conversation."""

    run = None
    directory = None

    def __init__(self, host, identity: dict, chat: str = "main", title: str | None = None):
        self.host, self.identity, self.chat = host, identity, chat
        self.client = Client(host, identity["id"])
        self.title = title or ("Main conversation" if chat == "main" else chat)
        self.mode = None
        self.model = None
        self.effort = None
        self.model_options = None
        self.meta = {}
        self.status = "IDLE"
        self.stopping = False
        self.life = {}
        self.background = {"busy": False, "stopping": False, "tasks": []}
        self.pending = {}  # code: the approval card that waits
        self.agent = {}
        self.live = None  # the reply being written (control.live)
        self.context = None  # the context in use at the last call (control.context)
        self.queue = {"held": False, "running": None, "queued": []}
        self.controls = True  # whether the host has the conversation control (control.py)
        self.history = None  # which history the host reads the records from
        self.wake = threading.Event()

    @property
    def session(self):
        return None

    def describe(self):
        self.life = self.client.get("life")
        bg = self.life.get("background") if isinstance(self.life, dict) else None
        if isinstance(bg, dict):
            self.background = bg
        return self.life

    def _sync_meta(self, meta) -> bool:
        if not isinstance(meta, dict):
            return False
        changed = False
        new_title = meta.get("title")
        if new_title and str(new_title) != self.title:
            self.title = str(new_title)
            changed = True
        new_mode = meta.get("mode")
        if new_mode != self.mode:
            self.mode = new_mode
            changed = True
        new_model = meta.get("model")
        if new_model != self.model:
            self.model = new_model
            changed = True
        new_effort = meta.get("effort")
        if new_effort != self.effort:
            self.effort = new_effort
            changed = True
        raw_options = meta.get("model_options")
        new_options = dict(raw_options) if isinstance(raw_options, dict) and raw_options else None
        if new_options != self.model_options:
            self.model_options = new_options
            changed = True
        if meta != self.meta:
            self.meta = dict(meta)
        return changed

    def _restored(self, answer) -> bool:
        """Whether a restored backup took the place of the history read so far. Its records are
        numbered on their own, so the number read last says nothing about them."""
        known, now = self.history, answer.get("history")
        self.history = now or known
        if not (known and now and known != now):
            return False
        self._sync_meta(answer.get("meta"))
        return True

    def _meta_record(self) -> dict:
        return {"event": "meta_now", "meta": dict(self.meta), "title": self.title, "mode": self.mode,
                "model": self.model, "effort": self.effort, "model_options": self.model_options,
                "agent_chat": self.chat}

    def _can_stream(self) -> bool:
        if callable(getattr(self.host, "stream", None)):
            return True
        return bool(getattr(self.host, "url", None) and getattr(self.host, "token", None))

    def _open_stream(self, after: int, cancellation):
        query = urlencode({"identity": self.identity["id"], "chat": self.chat, "after": int(after), "slim": 1})
        path = f"/api/agent/stream?{query}"
        custom = getattr(self.host, "stream", None)
        if callable(custom):
            return custom(path)
        url = getattr(self.host, "url", None)
        token = getattr(self.host, "token", None)
        if not url or not token:
            return None
        return open_url(
            f"{str(url).rstrip('/')}{path}",
            headers={"X-Session-API-Key": str(token)},
            timeout=SSE_TIMEOUT,
            cancellation=cancellation,
        )

    def _apply_frame(self, payload: dict, cursor: list):
        """Apply one atomic /api/agent/stream `event: chat` payload."""
        saw_turn_end = asked = False
        for row in payload.get("records") or ():
            seq = int(row.get("seq") or 0)
            if seq and seq <= cursor[0]:
                continue
            if seq:
                cursor[0] = seq
            ev = row.get("event")
            if ev == "approval":
                self._approval(row)
                asked = True   # on screen and waiting for the owner: seen
            elif ev == "turn_started":
                self.status = "RUNNING"
            elif ev in ("reply", "done", "error", "asleep", "spending_limit", "deferred", "interrupted"):
                saw_turn_end = True
            yield {**row, "agent_chat": self.chat}
        if saw_turn_end or asked:
            self._opened(cursor[0])
        if self._sync_meta(payload.get("meta")):
            yield self._meta_record()
        now = control.live(payload)
        if now != self.live:
            self.live = now
            yield {"event": "live_now", "live": now, "agent_chat": self.chat}
        used = control.context(payload)
        if used is not None and used != self.context:
            self.context = used
            yield {"event": "context_now", "context": used, "agent_chat": self.chat}
        raw_queue = payload.get("queue")
        if isinstance(raw_queue, dict):
            found = control._queue(raw_queue, self.chat)
            if found != self.queue:
                self.queue = found
                yield {"event": "queue_now", "queue": found, "agent_chat": self.chat}
        bg_changed = False
        raw_bg = payload.get("background")
        if isinstance(raw_bg, dict):
            prev_tag = background_tag({"background": self.background})
            self.background = raw_bg
            if isinstance(self.life, dict):
                self.life["background"] = raw_bg
            bg_changed = background_tag({"background": raw_bg}) != prev_tag
        emitted_state = False
        if "busy" in payload or "stopping" in payload or isinstance(raw_queue, dict):
            is_busy = bool(payload.get("busy")) or bool(self.queue.get("running"))
            is_stopping = bool(payload.get("stopping")) and is_busy
            status = "RUNNING" if is_busy else "IDLE"
            if status != self.status or is_stopping != self.stopping or (saw_turn_end and is_busy):
                self.status = status
                self.stopping = is_stopping
                emitted_state = True
                yield {"event": "agent_state", "status": status, "agent_chat": self.chat,
                       "busy": is_busy, "stopping": is_stopping, "background": self.background}
        if bg_changed and not emitted_state:
            yield {"event": "agent_state", "status": self.status, "agent_chat": self.chat,
                   "busy": self.status == "RUNNING", "stopping": self.stopping, "background": self.background}

    def _sse_reader(self, cursor: list, events, stop, sse_stop, cancel_holder: list):
        delay = RETRY_SECONDS
        while not stop.is_set() and not sse_stop.is_set():
            cancel = RequestCancellation()
            cancel_holder[0] = cancel
            if stop.is_set() or sse_stop.is_set():
                return
            try:
                stream = self._open_stream(cursor[0], cancel)
                if stream is None:
                    events.put(("fallback", None))
                    return
                enter = getattr(stream, "__enter__", None)
                if callable(enter):
                    with stream as response:
                        for event, data in read_sse(response):
                            if stop.is_set() or sse_stop.is_set():
                                return
                            delay = RETRY_SECONDS
                            if event == "chat" and data:
                                payload = json.loads(data)
                                if isinstance(payload, dict):
                                    events.put(("frame", payload))
                else:
                    for event, data in read_sse(stream):
                        if stop.is_set() or sse_stop.is_set():
                            return
                        delay = RETRY_SECONDS
                        if event == "chat" and data:
                            payload = json.loads(data)
                            if isinstance(payload, dict):
                                events.put(("frame", payload))
            except HTTPError as error:
                refused = _refused(error)
                if getattr(error, "code", None) == 404 or control.missing(refused):
                    events.put(("fallback", None))
                    return
            except Problem as error:
                if control.missing(error):
                    events.put(("fallback", None))
                    return
            except (OSError, IncompleteRead, Preempted, ValueError):
                if stop.is_set() or sse_stop.is_set():
                    return
            if stop.is_set() or sse_stop.is_set():
                return
            stop.wait(delay)
            delay = min(delay * 2, RETRY_LIMIT)

    def transcript_records(self, after: int = 0) -> list[dict]:
        """Unslimmed chat records for Ctrl+O (/transcript), including model_request and model_reply details."""
        after_seq = max(0, int(after))
        answer = self.client.get(
            "chat",
            chat=self.chat,
            after=after_seq,
            limit=5000 if after_seq == 0 else 0,
            background=1,
        )
        rows = (answer or {}).get("records") if isinstance(answer, dict) else None
        return [{**row, "agent_chat": self.chat} for row in (rows or ()) if isinstance(row, dict)]

    def records(self, stop):
        """Its record from the last HISTORY shown records on, then as it grows via
        /api/agent/stream SSE (falling back cleanly to HTTP polling when unavailable);
        every LOOK seconds refreshes life (spending) and cross-chat notices. When a backup is
        restored over the identity they end with a `restored` record: follow the chat anew."""
        bg_mode = _background_activity_mode(getattr(self, "background_activity_mode", "hidden"))
        bg_flag = 1 if bg_mode == "collapsed" else 0
        initial = self.client.get("chat", chat=self.chat, after=0, all=1, slim=1, background=bg_flag)
        if self._sync_meta(initial.get("meta")):
            yield self._meta_record()
        self._restored(initial)
        rows = initial["records"]
        after = max(
            max((int(row.get("seq") or 0) for row in rows), default=0),
            int(initial.get("newest_seq") or 0),
        )
        try:   # read through what is shown: what comes after it stays new
            # Nothing shown (all of it pruned for its age): plainly opened, as before.
            self.client.post("opened", {"chat": self.chat, **({"through": after} if after > 0 else {})})
        except Exception:
            pass
        for row in rows:
            if row.get("event") == "approval":
                self._approval(row)
        shown = [row for row in rows if row.get("event") not in QUIET][-HISTORY:]
        # With them, the bookkeeping between them (the model's calls): not printed, in the transcript.
        if shown:
            first_idx = next((idx for idx, row in enumerate(rows) if row is shown[0]), 0)
            shown = rows[first_idx:]
        # What still waits for the owner, however far back it was asked.
        shown = [row for row in self.pending.values() if row not in shown] + shown
        shown = fold_quiet_records(shown, mode=bg_mode)
        last_shown_idx = max((idx for idx, row in enumerate(shown) if row.get("event") not in QUIET), default=-1)
        for idx, row in enumerate(shown):
            extra = {"agent_chat": self.chat, "history": True}
            if row.get("event") == "interrupted" and idx == last_shown_idx:
                extra["is_latest"] = True
            yield {**row, **extra}
        seen, looked, first = {}, 0.0, True
        cursor = [after]
        if self._can_stream() and not stop.is_set():
            events = queue_mod.Queue()
            sse_stop = threading.Event()
            cancel_holder = [None]
            sse_received = False
            fallback = False
            reader = threading.Thread(
                target=self._sse_reader,
                args=(cursor, events, stop, sse_stop, cancel_holder),
                daemon=True,
            )
            reader.start()
            try:
                while not stop.is_set():
                    now = time.monotonic()
                    if now - looked >= LOOK:
                        looked = now
                        yield from self._look(seen, first, update_status=not sse_received)
                        first = False
                        continue
                    wait_s = min(0.2, max(0.01, LOOK - (now - looked)))
                    try:
                        kind, payload = events.get(timeout=wait_s)
                    except queue_mod.Empty:
                        continue
                    if kind == "fallback":
                        fallback = True
                        break
                    if kind == "frame":
                        sse_received = True
                        if self._restored(payload):
                            yield {**self._meta_record(), "event": "restored"}
                            return
                        yield from self._apply_frame(payload, cursor)
            finally:
                sse_stop.set()
                cancel = cancel_holder[0]
                if cancel is not None:
                    cancel.cancel()
            if not fallback or stop.is_set():
                return
        after = cursor[0]
        while not stop.is_set():
            if time.monotonic() - looked > LOOK:
                looked = time.monotonic()
                yield from self._look(seen, first)
                first = False
            answer = self.client.get("chat", chat=self.chat, after=after, slim=1)
            if self._restored(answer):
                yield {**self._meta_record(), "event": "restored"}
                return
            saw_turn_end = asked = False
            for row in answer["records"]:
                seq = int(row.get("seq") or 0)
                if seq and seq <= after:
                    continue
                if seq:
                    after = seq
                if row.get("event") == "approval":
                    self._approval(row)
                    asked = True   # on screen and waiting for the owner: seen
                if row.get("event") == "turn_started":
                    self.status = "RUNNING"
                elif row.get("event") in ("reply", "done", "error", "asleep", "spending_limit", "deferred", "interrupted"):
                    saw_turn_end = True
                yield {**row, "agent_chat": self.chat}
            if saw_turn_end or asked:
                self._opened(after)
            yield from self._control(answer, saw_turn_end=saw_turn_end)
            self.wake.wait(FAST if self.status == "RUNNING" or self.live or self.queue["queued"] else POLL)
            self.wake.clear()

    def _opened(self, through) -> None:
        """What was said while the chat is on screen is read, through record `through`: the
        list does not count it as new (it said "4 new" of a chat just read in full)."""
        try:
            self.client.post("opened", {"chat": self.chat, "through": through})
        except Exception:  # noqa: BLE001 - the count is a convenience; the chat goes on
            pass

    def _control(self, answer, *, saw_turn_end: bool = False):
        """What the host's conversation control says now, as records when it changed: the
        reply being written, and what waits in the queue."""
        if self._sync_meta(answer.get("meta")):
            yield self._meta_record()
        now = control.live(answer)
        if now != self.live:
            self.live = now
            yield {"event": "live_now", "live": now, "agent_chat": self.chat}
        used = control.context(answer)
        if used is not None and used != self.context:
            self.context = used
            yield {"event": "context_now", "context": used, "agent_chat": self.chat}
        if not self.controls:
            return
        try:
            found = control.queue(self.client, self.chat)
        except Problem as error:
            if control.missing(error):
                self.controls = False  # explicit "no such route": host predates queue route
            return
        except Exception:
            return
        before, self.queue = self.queue, found
        if found != before:
            yield {"event": "queue_now", "queue": found, "agent_chat": self.chat}
        # A turn runs from when the queue names it until it no longer does (a little after
        # its reply: the turn's own bookkeeping comes last).
        running = bool(found["running"])
        target = "RUNNING" if running else "IDLE"
        if running != bool(before["running"]) or target != self.status or (saw_turn_end and running):
            self.status = target
            yield {"event": "agent_state", "status": self.status, "agent_chat": self.chat, "busy": running}

    def nudge(self):
        """Read the record again now (something was just said or changed)."""
        self.wake.set()

    def _approval(self, row):
        req_id = row.get("id") or row.get("code")
        if not req_id:
            return
        if row.get("state") == "waiting":
            self.pending[req_id] = row
        else:
            self.pending.pop(req_id, None)

    def _look(self, seen, first, *, update_status: bool = True):
        try:
            self.life = self.client.get("life")
            listed = self.client.get("chats")["chats"]
        except Exception:
            return
        raw_bg = self.life.get("background") if isinstance(self.life, dict) else None
        bg_changed = False
        if isinstance(raw_bg, dict):
            prev_tag = background_tag({"background": self.background})
            self.background = raw_bg
            bg_changed = background_tag({"background": raw_bg}) != prev_tag
        emitted_state = False
        if update_status:
            busy = self.chat in (self.life.get("busy") or [])
            status = "RUNNING" if busy else "IDLE"
            if status != self.status:
                self.status = status
                emitted_state = True
                yield {"event": "agent_state", "status": status, "agent_chat": self.chat, "busy": busy,
                       "background": self.background}
        if bg_changed and not emitted_state:
            yield {"event": "agent_state", "status": self.status, "agent_chat": self.chat,
                   "busy": self.status == "RUNNING", "stopping": self.stopping, "background": self.background}
        if first:
            # What waits elsewhere when the chat opens: one line.
            marked = [f"{row['title']} {row['unread']} new" for row in listed
                      if row["chat"] != self.chat and row.get("unread")]
            for row in listed:
                seen[row["chat"]] = (row.get("updated"), None)
            if marked:
                yield {"event": "notice", "agent_chat": self.chat, "text": " · ".join(marked[:4]) + " · /sessions"}
            return
        for row in listed:
            if row["chat"] == self.chat:
                continue
            updated, after = seen.get(row["chat"], (None, None))
            if updated == row.get("updated"):
                continue
            records = self.client.get("chat", chat=row["chat"], after=after or 0)["records"] if after is not None \
                else self.client.get("chat", chat=row["chat"], after=0)["records"][-20:]
            last = max((int(r.get("seq") or 0) for r in records), default=(after or 0)) if records else after
            seen[row["chat"]] = (row.get("updated"), last)
            if after is None and updated is not None:
                records = [r for r in records if r.get("time", 0) >= updated]
            text = notice(row["title"], records)
            if text:
                yield {"event": "notice", "agent_chat": self.chat, "text": text[0], "style": text[1]}

    # What the chat does with it (terminal.COMMANDS' methods).

    def say(self, text, files=()):
        """The owner's words into the identity's queue ({"queued": id}); the record is read at once."""
        body = {"chat": self.chat, "text": text}
        if files:
            body["files"] = list(files)
        answer = self.client.post("say", body)
        self.nudge()
        return answer

    def send(self, text, files=()):
        uploaded = []
        for raw in files or ():
            path = Path(str(raw)).expanduser()
            if not path.is_file():
                raise Problem(f"attachment not found: {path}", "check the file path and try again",
                              code="attachment_missing")
            try:
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            except OSError as error:
                raise Problem(f"could not read attachment {path.name}: {error}",
                              "check file permissions and try again", code="attachment_read") from None
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            try:
                res = self.client.post("attach", {"chat": self.chat, "name": path.name, "type": mime, "data": encoded})
            except Problem:
                raise
            except Exception as error:
                raise Problem(f"failed to upload attachment {path.name}: {error}",
                              "try sending again", code="attachment_upload") from None
            if not (isinstance(res, dict) and res.get("id")):
                raise Problem(f"failed to upload attachment {path.name}: host returned no attachment id",
                              "try sending again", code="attachment_upload")
            uploaded.append(res["id"])
        return self.say(text, files=uploaded)

    def set_model(self, model=_UNSET, *, reasoning_effort=_UNSET, effort=_UNSET, model_options=_UNSET):
        """Update this chat's model, effort, and/or model_options via POST /api/agent/chats."""
        next_model = self.model if model is _UNSET else (model or None)
        if effort is not _UNSET:
            next_effort = effort or None
        elif reasoning_effort is not _UNSET:
            next_effort = reasoning_effort or None
        else:
            next_effort = self.effort
        next_options = self.model_options if model_options is _UNSET else (
            dict(model_options) if isinstance(model_options, dict) and model_options else None
        )
        body = {"action": "model", "chat": self.chat, "model": next_model, "effort": next_effort}
        if next_options:
            body["model_options"] = next_options
        answer = self.client.post("chats", body)
        self.model = next_model
        self.effort = next_effort
        self.model_options = next_options
        if isinstance(self.meta, dict):
            self.meta = {**self.meta, "model": next_model, "effort": next_effort, "model_options": next_options}
        self.nudge()
        return answer

    def worktree_status(self) -> dict:
        return self.client.get("worktree", chat=self.chat, action="status")

    def worktree_list(self, place: str | None = None) -> dict:
        return self.client.get("worktree", chat=self.chat, action="list", place=place)

    def merge_worktree(self) -> dict:
        answer = self.client.post("worktree", {"chat": self.chat, "action": "merge"})
        self.nudge()
        return answer

    def discard_worktree(self) -> dict:
        answer = self.client.post("worktree", {"chat": self.chat, "action": "discard"})
        self.nudge()
        return answer

    def confirm(self, accept=True, reason=None, request_id=None, remember=None):
        req_id = request_id or (next(iter(self.pending)) if len(self.pending) == 1 else None)
        if req_id is None:
            raise ValueError("nothing waits for your approval here" if not self.pending else
                             "several requests wait: answer the one shown")
        raw_scope = str(remember or "").strip().lower()
        if raw_scope in ("", "once", "step"):
            scope = "once"
        elif raw_scope in ("session", "place", "always", "app"):
            scope = raw_scope
        else:
            raise ValueError(f"unknown approval scope {remember!r}: use once, session, place, or always")
        if str(req_id).startswith("apr_") and getattr(self, "host", None) is not None:
            from ..host.app_client import AppClient
            from ..host.client import is_auth_or_validation_error

            try:
                answer = AppClient(self.host).approval_decide(
                    str(req_id),
                    "approve" if accept else "deny",
                    reason=reason or "",
                    remember_scope=scope if scope in ("once", "session", "always") else None,
                )
                self.pending.pop(req_id, None)
                return answer
            except Exception as error:  # noqa: BLE001
                if is_auth_or_validation_error(error):
                    raise
                if getattr(error, "status", None) not in (None, 404):
                    raise
        answer = self.client.post("approvals", {"id": req_id, "accept": bool(accept), "reason": reason or "",
                                                "scope": scope})
        self.pending.pop(req_id, None)
        if answer.get("handled_elsewhere"):
            raise ValueError(f"request was handled elsewhere ({answer.get('state')})")
        return answer

    def close(self):
        raise ValueError("an identity's chat does not end: /clear starts another one, /exit leaves")

    def steer(self, text, files=()):
        """Deliver a live mid-turn message directly into the running single-brain chat."""
        uploaded, fallback = [], []
        for raw in files or ():
            path = Path(str(raw)).expanduser()
            if not path.is_file():
                fallback.append(str(raw))
                continue
            try:
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                res = self.client.post("attach", {"chat": self.chat, "name": path.name, "type": mime, "data": encoded})
                if isinstance(res, dict) and res.get("id"):
                    uploaded.append(res["id"])
                else:
                    fallback.append(str(raw))
            except Exception:
                fallback.append(str(raw))
        body = {"chat": self.chat, "text": message(text, fallback)}
        if uploaded:
            body["files"] = uploaded
        answer = self.client.post("steer", body)
        self.nudge()
        return answer

    terminal_input = steer


def message(text, files=()) -> str:
    """A message with the files that go with it, as the identity's chat is told it."""
    return text + "".join(f"\n(attached: {path})" for path in files)


def _text(value, limit=160) -> str:
    return " ".join(str(value or "").split())[:limit]


def _file_badges(files) -> str:
    badges = []
    for item in files or ():
        if isinstance(item, dict):
            label = str(item.get("name") or item.get("id") or "file")
            mime = str(item.get("mime") or item.get("type") or "")
            prefix = "image" if mime.startswith("image/") else "file"
        else:
            label = Path(str(item)).name or str(item)
            prefix = "file"
        badges.append(f"[{prefix}: {label}]")
    return " ".join(badges)


def notice(title, records):
    """One "—" line about what is new in another chat, or None: what needs the owner first."""
    shown = [r for r in records if r.get("event") not in QUIET]
    if not shown:
        return None
    for row in reversed(shown):
        if row.get("event") == "approval" and row.get("state") == "waiting":
            return f"— {title}: waits for you · {_text(_approval_headline(row), 80)}", "#ff8700"
    for row in reversed(shown):
        if row.get("event") == "outcome" and row.get("end") in ("refused", "failed", "unknown"):
            what = _text(row.get("reason") or row.get("summary"), 100)
            return f"— {title}: {row.get('verb')} {row['end']}" + (f" ({what})" if what else ""), MARKS[row["end"]][1]
    for row in reversed(shown):
        if row.get("event") == "learned":
            return f"— {title}: learned {row.get('name')} · {EVIDENCE.get(row.get('evidence'), row.get('evidence'))}", \
                "magenta"
    for row in reversed(shown):
        if row.get("event") == "event" and row.get("addressed"):
            data = row.get("data") or {}
            return f"— {title}: {data.get('name') or data.get('from') or 'someone'} named it: " \
                   f"{_text(data.get('text'), 80)}", "dim"
    messages = sum(1 for r in shown if r.get("event") == "event")
    replies = [r for r in shown if r.get("event") == "reply"]
    if replies:
        return f"— {title}: {_text(replies[-1].get('text'), 100)}", "dim"
    if messages:
        return f"— {title}: {messages} new " + ("event" if messages == 1 else "events"), "dim"
    return None


def artifact_lines(record: dict, *, awaiting_approval: bool | None = None) -> list:
    """Format one artifact turn-footer entry (Markdown doc, HTML widget, image, or video)."""
    name = str(record.get("name") or "artifact.md")
    title = str(record.get("title") or name)
    summary = _text(record.get("summary"), 120)
    mime = str(record.get("mime") or "").lower()
    low = name.lower()
    is_html = mime == "text/html" or low.endswith((".html", ".htm"))
    is_video = mime.startswith("video/") or low.endswith((".mp4", ".webm", ".ogv", ".mov"))
    is_image = mime.startswith("image/") or low.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg"))
    awaiting = bool(record.get("request_approval")) if awaiting_approval is None else bool(awaiting_approval)
    suffix = " · awaiting approval" if awaiting else ""
    if is_html:
        label = "🧩 widget  "
    elif is_video:
        label = "🎬 video  "
    elif is_image:
        label = "🖼 image  "
    else:
        label = "📄 artifact  "
    out = [(f"{label}{title} ({name}){suffix}", "cyan")]
    if summary:
        out.append((f"  {summary}", "dim"))
    if awaiting:
        hint = f"  /artifacts {name} to review & approve"
    elif is_html or is_video or is_image:
        hint = f"  /artifacts {name} to open or inspect"
    else:
        hint = f"  /artifacts {name} to read"
    out.append((hint, "dim"))
    return out


def preview_lines(record: dict) -> list:
    """Format one in-app browser preview record for the terminal UI."""
    url = str(record.get("url") or "").strip()
    title = str(record.get("title") or url).strip()
    return [(f"🌐 preview  {title}", "cyan"), (f"  {url}", "dim")]


def child_chat_lines(record: dict) -> list:
    """Format one spawned window / sub-window record for the terminal UI."""
    title = str(record.get("title") or record.get("child") or "window").strip()
    state = str(record.get("state") or "opened").strip()
    rel = "window" if record.get("relation") == "new" else "sub-window"
    branch = str(record.get("branch") or "").strip()
    meta = " · ".join(part for part in (state, branch) if part)
    style = "red" if state == "failed" else ("green" if state == "done" else "cyan")
    out = [(f"  ↳ {rel}  {title} ({meta}) · /sessions", style)]
    summary = str(record.get("summary") or record.get("prompt") or "").strip()
    if summary:
        out.append((f"    {' '.join(summary.split())[:120]}", "dim"))
    return out


def order_chat_tree(chats: list[dict]) -> list[tuple[dict, int]]:
    """Order chats into `(row, depth)` pairs placing nested sub-windows immediately under
    their visible parent chat (orphans remain top-level at depth 0)."""
    rows = [r for r in (chats or ()) if isinstance(r, dict) and r.get("chat")]
    ids = {r["chat"] for r in rows}
    by_parent: dict[str, list[dict]] = {}
    roots: list[dict] = []
    for r in rows:
        pid = r.get("parent_chat")
        if pid and pid != r["chat"] and pid in ids:
            by_parent.setdefault(pid, []).append(r)
        else:
            roots.append(r)
    ordered: list[tuple[dict, int]] = []
    seen: set[str] = set()
    for root in roots:
        cid = root["chat"]
        if cid in seen:
            continue
        seen.add(cid)
        ordered.append((root, 0))
        for child in by_parent.get(cid, ()):
            chid = child["chat"]
            if chid not in seen:
                seen.add(chid)
                ordered.append((child, 1))
    for r in rows:
        if r["chat"] not in seen:
            ordered.append((r, 0))
    return ordered


_INTERNAL_META_VERBS = frozenset({
    "tree_evolve", "learn_skill", "forget_skill", "remember", "forget", "intend", "norm", "persona", "place_policy", "note_parent", "reaction",
})


def _is_silent_interrupted(record: dict) -> bool:
    """True for zero-output background wake interruptions that should stay silent in foreground feeds."""
    return (
        isinstance(record, dict)
        and record.get("event") == "interrupted"
        and record.get("silent") is True
        and not record.get("text")
        and not record.get("resumable_run")
    )


def _format_interrupted_reason(record: dict) -> str:
    """Concise SSOT interruption status label matching Desktop UI `formatInterruptedReason`."""
    code = str(record.get("reason_code") or "").strip()
    raw = _text(record.get("reason"), 120)
    if code == "owner_stopped" or raw in ("", "stopped", "the owner stopped it"):
        return ""
    if code == "host_quit" or raw == "the host quit":
        return "host stopped"
    if code == "unexpected_shutdown" or raw == "interrupted by unexpected shutdown":
        return "unexpected shutdown"
    if code == "reaction_stopped" or raw.startswith("the reaction "):
        if raw.startswith("the reaction ") and raw.endswith(" stopped it"):
            name = raw[len("the reaction "):-len(" stopped it")].strip()
            if name:
                return f"rule {name}"
        return "stopped by rule"
    return raw


def _is_quiet_bg_record(record: dict) -> bool:
    """True for low-signal background autonomy records that fold together in history
    (1:1 semantic parity with Web `chat.js` `foldQuietBackground`)."""
    ev = record.get("event")
    if ev == "event":
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        return not (data.get("text") and (data.get("name") or data.get("from")))
    if ev in ("reaction", "learned", "review"):
        return True
    if ev == "woken":
        whys = [str(w) for w in (record.get("why") or [])]
        return "resumed_after_restart" not in whys
    if ev == "done" and record.get("note"):
        return True
    return False


def _is_internal_meta_action(record: dict) -> bool:
    ev = record.get("event")
    if ev == "action":
        return str(record.get("verb") or "") in _INTERNAL_META_VERBS
    if ev == "outcome":
        return str(record.get("verb") or "") in _INTERNAL_META_VERBS and record.get("end") == "done"
    return False


def _is_quiet_bg_step(record: dict) -> bool:
    """True for clean tool-step records inside an active silent background wake."""
    ev = record.get("event")
    if ev == "task_step":
        kind = record.get("kind")
        if kind == "error" or record.get("ok") is False:
            return False
        if kind == "cell" and record.get("status") not in (None, "", "ok", "finished"):
            return False
        return True
    if ev == "action":
        return True
    if ev == "outcome":
        return record.get("end") == "done"
    return False


def _background_activity_mode(value) -> str:
    return "collapsed" if value == "collapsed" else "hidden"


def fold_quiet_records(records: list, *, mode: str = "collapsed") -> list:
    """Collapse (``mode="collapsed"``) or omit (``mode="hidden"``) runs of consecutive
    silent background records (including clean tool steps inside silent wakes) while leaving
    all dialogue, replies, approvals, failed actions, and errors unfolded (1:1 parity with
    Web `chat.js` `foldQuietBackground`)."""
    hide = _background_activity_mode(mode) == "hidden"
    out: list = []
    run: list[dict] = []
    wake_buf: list[dict] | None = None

    def _commit_wake() -> None:
        nonlocal wake_buf
        if wake_buf:
            run.extend(wake_buf)
            wake_buf = None

    def _flush() -> None:
        if not run:
            return
        if hide:
            run.clear()
            return
        if len(run) == 1 and run[0].get("event") not in ("learned", "review") and not _is_internal_meta_action(run[0]):
            out.append(run[0])
            run.clear()
            return
        events = wakes = reactions = dones = skill_steps = cell_steps = direct_actions = learned = meta_actions = 0
        last_event = ""
        for item in run:
            ev = item.get("event")
            if ev == "event":
                events += 1
                if item.get("kind"):
                    last_event = str(item["kind"])
            elif ev == "woken":
                wakes += 1
            elif ev == "reaction":
                reactions += 1
            elif ev == "done":
                dones += 1
            elif ev in ("learned", "review"):
                learned += 1
            elif ev == "task_step":
                if item.get("kind") == "skill":
                    skill_steps += 1
                elif item.get("kind") == "cell":
                    cell_steps += 1
            elif ev == "action":
                if _is_internal_meta_action(item):
                    meta_actions += 1
                else:
                    direct_actions += 1
        steps = skill_steps or cell_steps or direct_actions
        updates = max(learned, meta_actions) if (learned or meta_actions) else 0
        out.append({
            "event": "quiet_cluster",
            "seq": run[0].get("seq"),
            "time": run[-1].get("time"),
            "events": events,
            "wakes": wakes,
            "reactions": reactions,
            "dones": dones,
            "steps": steps,
            "updates": updates,
            "last_event": last_event,
            "count": len(run),
        })
        run.clear()

    for row in records:
        if not isinstance(row, dict):
            _commit_wake()
            _flush()
            out.append(row)
            continue
        ev = row.get("event")
        if ev in QUIET and ev not in ("woken", "done", "event", "reaction", "learned", "review", "task_step", "action", "outcome"):
            # Transparent bookkeeping (turn_started, model_request, etc.) does not break a silent wake.
            continue
        if _is_silent_interrupted(row):
            if wake_buf is not None:
                _commit_wake()
            continue
        if ev == "woken" and _is_quiet_bg_record(row):
            _commit_wake()
            # Drop the immediately preceding reaction trigger for this wake so expanded/unfolded
            # output never duplicates the same wake trigger twice (parity with Web GUI).
            if run and run[-1].get("event") == "reaction":
                run.pop()
            wake_buf = [row]
            continue
        if wake_buf is not None:
            if _is_quiet_bg_step(row) or ev in ("learned", "review") or _is_internal_meta_action(row):
                wake_buf.append(row)
                continue
            if ev == "done":
                if row.get("note"):
                    wake_buf.append(row)
                _commit_wake()
                continue
            if _is_quiet_bg_record(row):
                _commit_wake()
                run.append(row)
                continue
            # Substantive event (reply, approval, error, failed outcome, user, etc.):
            # flush earlier silent wakes, then emit this wake's records unfolded!
            _flush()
            out.extend(wake_buf)
            wake_buf = None
            out.append(row)
            continue
        if _is_quiet_bg_record(row) or _is_internal_meta_action(row):
            run.append(row)
        else:
            _flush()
            out.append(row)
    _commit_wake()
    _flush()
    return out


def _thinking_mode(value) -> str:
    if value in ("collapsed", "expanded", "hidden"):
        return value
    return "collapsed"


def _reaction_line(reactions) -> str:
    """Compact grouped reaction summary for TUI parity with Desktop App reaction pills."""
    if not isinstance(reactions, list) or not reactions:
        return ""
    counts: dict[str, int] = {}
    for item in reactions:
        if not isinstance(item, dict):
            continue
        tok = str(item.get("reaction") or "").strip()
        if not tok:
            continue
        counts[tok] = counts.get(tok, 0) + 1
    if not counts:
        return ""
    return " · ".join(f"{tok} ×{cnt}" if cnt > 1 else tok for tok, cnt in counts.items())


def presence_text(life_status) -> str:
    """Peripheral ambient status line from `Life.status()` (SSOT across GUI and TUI)."""
    pres = (life_status or {}).get("presence") if isinstance(life_status, dict) else None
    if not isinstance(pres, dict):
        return ""
    return _text(pres.get("text"), 48)


def background_tag(life_status) -> str:
    """Compact dim status tag for active background maintenance (empty when idle)."""
    bg = (life_status or {}).get("background") if isinstance(life_status, dict) else None
    if not isinstance(bg, dict) or not bg.get("busy"):
        return ""
    if bg.get("stopping"):
        return "stopping"
    tasks = bg.get("tasks") if isinstance(bg.get("tasks"), list) else []
    if any(isinstance(t, dict) and t.get("kind") == "dream" for t in tasks):
        return "consolidating"
    if any(isinstance(t, dict) and t.get("kind") == "review" for t in tasks):
        return "learning"
    return "background"


def lines(record, *, thinking: str = "collapsed", background_activity: str = "collapsed") -> list:
    """A record of a chat as (text, style) lines; ("answer", text) for a reply in Markdown."""
    mode = _thinking_mode(thinking)
    bg_mode = _background_activity_mode(background_activity)
    kind = record.get("event")
    if kind in QUIET or kind == "agent_state":
        return []
    if bg_mode == "hidden":
        if kind == "quiet_cluster":
            return []
        if kind not in ("learned", "review") and (_is_quiet_bg_record(record) or _is_internal_meta_action(record)):
            return []
    if kind == "quiet_cluster":
        events = int(record.get("events") or 0)
        wakes = int(record.get("wakes") or 0)
        reactions = int(record.get("reactions") or 0)
        dones = int(record.get("dones") or 0)
        steps = int(record.get("steps") or 0)
        updates = int(record.get("updates") or 0)
        count = int(record.get("count") or 0)
        last_ev = str(record.get("last_event") or "")
        parts = []
        if events:
            suffix = f" ({last_ev})" if last_ev and events == count else ""
            parts.append(("1 event" if events == 1 else f"{events} events") + suffix)
        if wakes:
            parts.append("1 wake" if wakes == 1 else f"{wakes} wakes")
        elif reactions and not events:
            parts.append("1 reaction" if reactions == 1 else f"{reactions} reactions")
        if dones and not wakes:
            parts.append("1 silent turn" if dones == 1 else f"{dones} silent turns")
        if steps:
            parts.append("1 step" if steps == 1 else f"{steps} steps")
        if updates:
            parts.append("1 update" if updates == 1 else f"{updates} updates")
        label = "background" if (wakes or dones or steps) else ("internal" if updates and not events else "events")
        summary = " · ".join(parts) or f"{count} items"
        return [(f"— {label} · {summary}", "dim")]
    if kind == "notice":
        return [(record["text"] if record["text"].startswith("—") else f"— {record['text']}",
                 record.get("style") or "dim")]
    if kind == "user":
        channel = f"  ({record['channel']})" if record.get("channel") else ""
        text = str(record.get("text") or "")
        badges = _file_badges(record.get("files"))
        attached = (("  " if text else "") + badges) if badges else ""
        out = [(f"› {text}{attached}{channel}", "bold")]
        rline = _reaction_line(record.get("reactions"))
        if rline:
            out.append((f"  {rline}", "dim"))
        return out
    if kind in ("reply", "commentary"):
        out = []
        reasoning = str(record.get("reasoning") or "").strip()
        if reasoning and mode == "expanded":
            clipped = "\n".join(formats.clip_lines(reasoning, 12))
            if clipped:
                out.append((clipped, "dim italic"))
        elif reasoning and mode == "collapsed":
            t_dur = _fmt_step_duration({"seconds": record.get("thinking_seconds")})
            dur_str = f" ({t_dur})" if t_dur else ""
            out.append((f"  · Thought{dur_str}", "dim"))
        out.append(("answer", str(record.get("text") or "")))
        rline = _reaction_line(record.get("reactions"))
        if rline:
            out.append((f"  {rline}", "dim"))
        return out
    if kind == "action":
        verb = str(record.get("verb") or "action")
        args = record.get("args") or {}
        if verb == "python":
            what = record.get("goal") or str(args.get("code") or "").splitlines()[0] if args.get("code") else ""
            return [(f"▸ run · {_text(what, 100)}" if what else "▸ run", "#5f87ff")]
        if verb == "delegate":
            what = record.get("goal") or args.get("task") or ""
            return [(f"▸ sub-agent · {_text(what, 100)}" if what else "▸ sub-agent", "#5f87ff")]
        what = record.get("goal") or args.get("text") or args.get("command") or ""
        target = f" {record['object']}" if record.get("object") else ""
        return [(f"▸ {verb}{target}" + (f" · {_text(what, 100)}" if what else ""), "#5f87ff")]
    if kind == "outcome":
        end = record.get("end") or "unknown"
        mark, colour = MARKS.get(end, ("·", "dim"))
        why = _text(record.get("reason") or record.get("summary"), 120)
        return [(f"  {mark} {record.get('verb')} {end}" + (f" — {why}" if why else ""), colour)]
    if kind == "event":
        data = record.get("data") or {}
        who = data.get("name") or data.get("from")
        said = data.get("text") or data.get("value") or ""
        return [(f"◆ {record.get('place') or 'event'}  {record.get('kind')}"
                 + (f" · {who}" if who else "") + (f": {_text(said, 120)}" if said else ""), "yellow")]
    if kind == "reaction":
        return [(f"↳ tree: {record.get('about') or record.get('node')}" + (f" → {record['answer']}"
                                                                         if isinstance(record.get("answer"), str) else ""),
                 "dim")]
    if kind == "woken":
        reasons = ["resumed after restart" if str(w) == "resumed_after_restart" else str(w) for w in (record.get("why") or [])]
        return [(f"— woken: {', '.join(reasons) or 'something to think about'}", "dim")]
    if kind == "learned":
        what = record.get("kind")
        if what == "memory":
            return [(f"＋ noted  {record.get('name')} · {record.get('scope') or 'private'}", "magenta")]
        if what == "reaction":
            return [(f"＋ node  {record.get('under') or 'root'} › {record.get('name')} · "
                     f"{EVIDENCE.get(record.get('evidence'), record.get('evidence'))}", "magenta")]
        level = record.get("evidence")
        if level == "effective":
            return [(f"↑ effective  {record.get('name')}", "green")]
        if level == "undone":
            return [(f"undone  {record.get('name')} · no longer loaded", "#ff8700")]
        return [(f"＋ learned  {record.get('name')} · {EVIDENCE.get(level, level)}", "magenta")]
    if kind == "approval":
        state = record.get("state")
        if state == "waiting":
            headline = _approval_headline(record)
            where = f" · in {record['in_chat']}" if record.get("in_chat") else ""
            return [(f"● {headline}{where}", "#ff8700")]
        return [(f"  {state}" + (f" · {record['reason']}" if record.get("reason") and
                                  record.get("reason") != state else ""), "dim")]
    if kind in ("asleep", "spending_limit"):
        return [("— today's limit is reached: you still get answers; everything else waits until budget replenishes; "
                 "reactions keep running.", "#ff8700"),
                (f"  {record.get('fix') or '/usage raise DOLLARS raises today' + chr(39) + 's limit'}", "dim")]
    if kind == "awake":
        return [(f"— awake: {record.get('reason') or ''}", "dim")]
    if kind == "summary":
        return [("— summary", "dim")] + [(f"  {line}", "dim") for line in str(record.get("text") or "").splitlines()]
    if kind == "life":
        state = record.get("state")
        return [] if state == "started" else [(f"— {state}", "dim")]
    if kind == "calendar":
        entry = record.get("entry") or {}
        return [(f"＋ calendar  {entry.get('title')} · {formats.timestamp(entry.get('at'))}", "magenta")]
    if kind == "channel":
        # What its channel's package says to do with the code (the package's own words).
        said = record.get("text")
        said = said.get("en") if isinstance(said, dict) else said
        if record.get("owner_code"):
            return [(f"— bind the owner of {record.get('account')}: {said or 'send it this code from your own account'} · "
                     f"{record['owner_code']}", "#ff8700")]
        pairing = record.get("pairing")
        if isinstance(pairing, dict):
            return [(f"— {pairing.get('name') or pairing.get('user')} asks to talk to {record.get('account')} · code "
                     f"{pairing.get('code')} · /channels answers", "#ff8700")]
        return []
    if kind == "error":
        # As every frontend says a failure: the reason, then what to do and where the log is.
        first, *rest = problem_lines(Problem.of(record, str(record.get("error") or "the turn failed")))
        return [(first, "red"), *[(f"  {line}", "dim") for line in rest]]
    if kind == "artifact":
        return artifact_lines(record)
    if kind == "preview":
        return preview_lines(record)
    if kind == "child_chat":
        return child_chat_lines(record)
    if kind == "task_step":
        step_kind = record.get("kind") or "status"
        sec = record.get("seconds")
        dur = f" · {float(sec):.1f}s" if isinstance(sec, (int, float)) and sec >= 0 else ""
        if step_kind == "thought":
            raw_text = str(record.get("text") or "").strip()
            if not raw_text or mode == "hidden":
                return []
            t_dur = _fmt_step_duration(record)
            dur_str = f" ({t_dur})" if t_dur else ""
            if mode == "expanded":
                clipped = "\n".join(formats.clip_lines(raw_text, 12))
                out = [(f"  · Thought{dur_str}", "dim")]
                if clipped:
                    out.append((clipped, "dim italic"))
                return out
            return [(f"  · Thought{dur_str}", "dim")]
        if step_kind == "think":
            if record.get("history"):
                return []
            call = record.get("call")
            model = str(record.get("model") or "").rsplit("/", 1)[-1]
            parts = [f"Thinking #{call}" if call is not None else "Thinking"]
            if model:
                parts.append(model)
            return [(f"  · {' · '.join(parts)}{dur}", "dim")]
        if step_kind == "cell":
            num = f"#{record['number']} " if record.get("number") is not None else ""
            code = _text(record.get("code") or "run cell", 90)
            ok = record.get("status") in (None, "ok", "finished")
            return [(f"  {'✓' if ok else '✗'} {num}{code}{dur}", "dim" if ok else "red")]
        if step_kind == "skill":
            ok = record.get("ok") is not False
            label = _text(_skill_label(record), 120)
            skill_dur = _fmt_step_duration(record)
            dur_str = f" ({skill_dur})" if skill_dur else ""
            hint = _skill_failure_hint(record, label) if not ok else ""
            hint_str = f" — {hint}" if hint else ""
            return [(f"  {'✓' if ok else '✗'} {label}{dur_str}{hint_str}", "dim" if ok else "red")]
        if step_kind == "error":
            return [(f"  ✗ {_text(record.get('label') or 'error', 100)}", "red")]
        label = _text(record.get("label"), 90)
        return [(f"  · {label}{dur}", "dim")] if label else []
    if kind == "interrupted":
        if _is_silent_interrupted(record):
            return []
        # What it had written when it was stopped stays on the screen (it is not what the model is told).
        why = _format_interrupted_reason(record)
        written = [("answer", str(record["text"]))] if record.get("text") else []
        historical = bool(record.get("history")) and not bool(record.get("is_latest"))
        if historical:
            tail = ""
        elif record.get("resumable_run"):
            tail = ' · Send "Continue" to resume from checkpoint'
        else:
            tail = " · What should it do instead?"
        return [*written, ("⎿  Interrupted" + (f" ({why})" if why else "") + tail, "dim")]
    if kind == "compacted" and not record.get("history"):
        count = record.get("messages")
        return [("— compacted: " + (f"{count} earlier messages are" if count else "the earlier part is") + " now a summary", "dim")]
    if kind == "deferred":
        return [(f"— deferred: {_text(record.get('reason'), 120)}", "dim")]
    if kind == "done":
        return [(f"— done: {_text(record.get('note'), 120)}", "dim")] if record.get("note") else []
    return []


def _approval_headline(record: dict) -> str:
    """Single-line human-readable approval headline from SSOT structured fields."""
    title = record.get("title")
    if isinstance(title, dict):
        head = str(title.get("en") or title.get("zh") or "").strip()
    else:
        head = str(title or "").strip()
    target = str(record.get("target") or "").strip()
    if head and target and target.lower() != head.lower():
        return f"{head}: {target}"
    return head or target or str(record.get("what") or "")


def approval_ask(record) -> dict:
    """What the chat asks for an approval card: SSOT headline/target, effect label,
    and Desktop-aligned approval answers (including place scope when applicable)."""
    from ..runtime.safety import authority as safety_authority

    eff_label = record.get("effect_label")
    if isinstance(eff_label, dict):
        kind_label = str(eff_label.get("en") or eff_label.get("zh") or "").strip()
    else:
        raw_verb = str(record.get("verb") or "").strip()
        kind_label = "" if raw_verb.lower() in ("other", "tool", "action", "task step") else raw_verb
    left = max(0, round((float(record.get("expires") or 0) - time.time()) / 60)) if record.get("expires") else None
    parts = [p for p in (kind_label, record.get("place"), f"expires in {left} min" if left else "") if p]
    eff = str(record.get("effect") or "").strip().lower()
    allow_session = eff not in ("credentials", "login")
    allow_place = bool(str(record.get("place") or "").strip()) and eff in safety_authority.APPROVE
    options = [("once", "Allow once")]
    if allow_session:
        options.append(("session", "Allow for this session"))
    if allow_place:
        options.append(("place", "Allow for this place"))
    options.append((None, "Deny"))
    return {"what": _approval_headline(record), "why": " · ".join(str(p) for p in parts),
            "options": options,
            "request_id": record.get("id") or record.get("code")}


def _fmt_step_duration(record: dict) -> str:
    sec = record.get("seconds")
    if sec is None:
        sec = record.get("duration")
    if sec is None and isinstance(record.get("result"), dict):
        sec = record["result"].get("seconds")
    if not isinstance(sec, (int, float)) or isinstance(sec, bool) or sec < 0.05:
        return ""
    if sec < 1:
        return f"{round(sec * 1000)}ms"
    if sec < 10:
        return f"{sec:.1f}s"
    if sec < 60:
        return f"{round(sec)}s"
    return f"{int(sec // 60)}m {round(sec % 60)}s"


def _fmt_cmd(cmd) -> str:
    if isinstance(cmd, (list, tuple)):
        parts = []
        for part in cmd:
            s = str(part)
            parts.append(json.dumps(s) if any(ch.isspace() for ch in s) else s)
        return " ".join(parts)
    return str(cmd or "")


def _skill_label(record: dict) -> str:
    skill = str(record.get("skill") or "").strip()
    args = record.get("args") if isinstance(record.get("args"), dict) else {}
    res = record.get("result") if isinstance(record.get("result"), dict) else {}
    low = skill.lower()
    raw = str(record.get("label") or "").strip()
    generic_bare = {"run", "read", "edit", "write", "search", "tool", "skill", "run run", "read read", "edit edit"}
    if raw and raw.lower() not in generic_bare:
        return raw
    title = " ".join(str(args.get("title") or "").split()).strip()
    if low in ("read", "read_file") or low.endswith(".read"):
        path = args.get("path") or args.get("file") or res.get("path") or ""
        s_line, e_line = res.get("start_line") or args.get("start_line"), res.get("end_line") or args.get("end_line")
        span = f"#L{s_line}-{e_line}" if s_line and e_line and e_line != s_line else (f"#L{s_line}" if s_line else "")
        if path:
            return f"Read {path}{span}".strip()
        return f"Read {title}".strip() if title and title.lower() not in generic_bare else "Read file"
    if low in ("write", "write_file", "edit", "edit_file") or low.endswith((".write", ".edit")):
        verb = "Create" if res.get("created") is True else "Edit"
        path = args.get("path") or args.get("file") or res.get("path") or ""
        if path:
            return f"{verb} {path}".strip()
        return f"{verb} {title}".strip() if title and title.lower() not in generic_bare else f"{verb} file"
    if low in ("run", "start", "run_command", "start_process", "shell", "bash") or low.endswith((".run", ".start")):
        cmd = _fmt_cmd(args.get("command") or args.get("cmd") or res.get("command") or "").strip()
        if cmd:
            return f"Run {cmd}".strip()
        if title and title.lower() not in generic_bare:
            return f"Run {title}".strip()
        return "Run command"
    if low in ("web_search", "search") or low.endswith((".web_search", ".search")):
        q = args.get("query") or args.get("q") or res.get("query") or title or ""
        return f"Search {q}".strip() if q and str(q).lower() not in generic_bare else "Search"
    if low == "mcp" or low.startswith(("mcp.", "mcp:")):
        tool = args.get("tool") or args.get("name") or (skill[4:] if low.startswith(("mcp.", "mcp:")) else "")
        return f"MCP {tool}".strip()
    return raw or title or skill or "skill"


def _skill_failure_hint(record: dict, label: str) -> str:
    res = record.get("result") if isinstance(record.get("result"), dict) else {}
    hints = []
    exit_code = res.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        tag = f"exit {exit_code}"
        if tag not in label:
            hints.append(tag)
    err = str(res.get("error") or res.get("message") or record.get("error") or "").strip()
    if err:
        short_err = _text(err, 80)
        if short_err and short_err not in label:
            hints.append(short_err)
    return " · ".join(hints)


def _task_step_detail_lines(record: dict) -> list[str]:
    rest: list[str] = []
    if record.get("kind") == "thought":
        text = str(record.get("text") or "").strip()
        if text:
            rest.extend(text.splitlines())
        return rest
    args = record.get("args") if isinstance(record.get("args"), dict) else {}
    res = record.get("result") if isinstance(record.get("result"), dict) else {}

    if args:
        cmd = args.get("command") if "command" in args else args.get("cmd")
        if cmd not in (None, "", []):
            rest.append(f"command: {_fmt_cmd(cmd)}")
        path = args.get("path") or args.get("file")
        if path:
            rest.append(f"path: {path}")
        if args.get("cwd"):
            rest.append(f"cwd: {args['cwd']}")
        env_keys = args.get("env_keys")
        if isinstance(env_keys, (list, tuple)) and env_keys:
            rest.append(f"env_keys: {', '.join(map(str, env_keys))}")
        if args.get("query") or args.get("q"):
            rest.append(f"query: {args.get('query') or args.get('q')}")
        if args.get("url"):
            rest.append(f"url: {args['url']}")
        if args.get("tool") or args.get("server"):
            tool_desc = "/".join(str(x) for x in (args.get("server"), args.get("tool")) if x)
            rest.append(f"tool: {tool_desc}")
        known_arg_keys = {"command", "cmd", "path", "file", "cwd", "env_keys", "query", "q", "url", "tool", "server",
                          "offset", "limit", "start_line", "end_line", "expected"}
        extra_args = {k: v for k, v in args.items() if k not in known_arg_keys and v not in (None, "", {}, [])}
        if extra_args:
            rest.append(f"args: {json.dumps(extra_args, ensure_ascii=False)}")

    if res:
        if res.get("exit_code") is not None:
            rest.append(f"exit_code: {res['exit_code']}")
        meta = []
        if res.get("created") is True:
            meta.append("created")
        if isinstance(res.get("added"), int) or isinstance(res.get("removed"), int):
            added = res.get("added", 0)
            removed = res.get("removed", 0)
            meta.append(f"+{added}/-{removed}")
        elif isinstance(res.get("lines"), int):
            meta.append(f"{res['lines']} lines")
        if res.get("start_line") is not None:
            s_ln, e_ln = res.get("start_line"), res.get("end_line")
            meta.append(f"L{s_ln}-{e_ln}" if e_ln and e_ln != s_ln else f"L{s_ln}")
        if meta:
            rest.append("summary: " + " · ".join(meta))

        err = res.get("error") or res.get("message")
        if err:
            rest.append(f"error: {err}")

        diff = res.get("diff")
        if isinstance(diff, str) and diff.strip():
            rest.append("diff:")
            d_lines = diff.splitlines()
            rest.extend(f"  {ln}" for ln in d_lines[:80])
            if len(d_lines) > 80 or res.get("diff_truncated"):
                rest.append("  … (diff truncated)")

        output = res.get("output") if res.get("output") is not None else (res.get("stdout") or res.get("stderr"))
        if isinstance(output, str) and output:
            rest.append("output:")
            o_lines = output.splitlines()
            rest.extend(f"  {ln}" for ln in o_lines[:80])
            if len(o_lines) > 80 or res.get("output_truncated") or res.get("truncated"):
                rest.append("  … (output truncated)")
        if res.get("output_file"):
            rest.append(f"output_file: {res['output_file']}")

        items = res.get("items")
        if isinstance(items, list) and items:
            rest.append("items:")
            for item in items[:20]:
                if isinstance(item, dict):
                    title = str(item.get("title") or item.get("url") or "").strip()
                    url = str(item.get("url") or "").strip()
                    rest.append(f"  - {title} ({url})" if url and url != title else f"  - {title}")
                else:
                    rest.append(f"  - {item}")

        if res.get("value") not in (None, ""):
            val = res["value"]
            val_text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=2)
            val_lines = val_text.splitlines()
            rest.append("value:")
            rest.extend(f"  {ln}" for ln in val_lines[:40])
            if len(val_lines) > 40:
                rest.append("  …")

    # Cell output / error expansion
    if record.get("kind") == "cell":
        cell_out = str(record.get("output") or "").strip()
        if cell_out:
            rest.append("output:")
            c_lines = cell_out.splitlines()
            rest.extend(f"  {ln}" for ln in c_lines[:40])
            if len(c_lines) > 40:
                rest.append("  …")
        if record.get("error"):
            rest.append(f"error: {record['error']}")
    return rest


def details(records, *, live: dict | None = None) -> list:
    """The records in full for the transcript viewer, as (starts a turn, lines): each with its
    time; a model call with its model, a reply with its reasoning, tokens and cost, an action with
    all of its arguments, an outcome with what came back. When `live` carries in-flight reasoning,
    it is appended at the end so Ctrl+O can inspect thinking mid-turn."""
    out = []
    for record in records:
        kind = record.get("event")
        if kind in ("agent_state", "notice", "live_now", "queue_now", "context_now", "queued", "wake_queued", "opened",
                    "queue"):
            continue
        when = time.strftime("%H:%M:%S", time.localtime(record["time"])) if record.get("time") else "--:--:--"
        rest = []
        if kind == "user":
            first, *rest = str(record.get("text") or "").splitlines() or [""]
            badges = _file_badges(record.get("files"))
            head = f"› {first}" + (f"  {badges}" if badges else "")
        elif kind == "turn_started":
            head = f"turn started ({record.get('whose') or 'owner'})"
        elif kind == "model_request":
            if not any(k in record for k in ("model", "role", "messages", "message_count")):
                continue
            raw_count = record.get("message_count")
            msg_count = (
                raw_count
                if isinstance(raw_count, int) and not isinstance(raw_count, bool)
                else len(record.get("messages") or ())
            )
            head = f"model call ({record.get('role') or 'dialogue'}) · {record.get('model') or 'model'} · " \
                   f"{msg_count} messages"
        elif kind == "model_reply":
            if not any(k in record for k in ("usage", "text", "reasoning", "role")):
                continue
            usage = record.get("usage") or {}
            cost = usage.get("cost_usd")
            head = f"model reply ({record.get('role') or 'dialogue'}) · {int(usage.get('input_tokens') or 0)} in · " \
                   f"{int(usage.get('output_tokens') or 0)} out tokens" + (f" · ${float(cost):.4f}" if cost else "")
            reasoning = str(record.get("reasoning") or "").strip()
            body_lines = str(record.get("text") or "").splitlines()
            if reasoning:
                rest = ["thinking:", *[f"  {ln}" for ln in reasoning.splitlines()]]
                if body_lines:
                    rest.extend(["", *body_lines])
            else:
                rest = body_lines
        elif kind in ("reply", "commentary"):
            head = "commentary" if kind == "commentary" else "reply"
            reasoning = str(record.get("reasoning") or "").strip()
            body_lines = str(record.get("text") or "").splitlines()
            if reasoning:
                t_dur = _fmt_step_duration({"seconds": record.get("thinking_seconds")})
                t_head = f"thinking ({t_dur}):" if t_dur else "thinking:"
                rest = [t_head, *[f"  {ln}" for ln in reasoning.splitlines()]]
                if body_lines:
                    rest.extend(["", *body_lines])
            else:
                rest = body_lines
        elif kind in ("action", "action_result", "outcome"):
            head = " ".join(str(part) for part in (kind, record.get("verb"), record.get("object"), record.get("end"))
                            if part)
            body = {key: value for key, value in record.items()
                    if key in ("args", "goal", "reason", "summary", "data", "result", "place") and value not in (None, "", {})}
            rest = json.dumps(body, ensure_ascii=False, indent=2).splitlines() if body else []
        elif kind == "task_step":
            shown = [text.strip() for text, _ in lines(record, thinking="collapsed") if text != "answer"]
            if shown:
                head, *rest = shown
            else:
                step_kind = record.get("kind") or "status"
                head = f"task_step {step_kind}" + (f" · {record.get('label')}" if record.get("label") else "")
            rest.extend(_task_step_detail_lines(record))
        else:
            shown = [text for text, _ in lines(record, thinking="collapsed") if text != "answer"]
            if shown:
                head, *rest = shown
            else:
                body = {key: value for key, value in record.items()
                        if key not in ("seq", "event", "time", "agent_chat", "history")}
                head = kind + (" " + json.dumps(body, ensure_ascii=False) if body else "")
        out.append((kind == "user", [f"{when}  {head}", *[f"          {line}" for line in rest]]))
    live_reasoning = str((live or {}).get("reasoning") or "").strip()
    if live_reasoning:
        since = (live or {}).get("thinking_since") or (live or {}).get("since")
        when = time.strftime("%H:%M:%S", time.localtime(float(since))) if isinstance(since, (int, float)) else "--:--:--"
        out.append((False, [f"{when}  thinking (live)", *[f"          {ln}" for ln in live_reasoning.splitlines()]]))
    return out


def spend(life) -> str:
    if not life or life.get("budget_available") is False or life.get("spent_today") is None:
        return ""
    return f"${float(life['spent_today']):.2f} today / ${float(life.get('budget') or 0):.2f}"
