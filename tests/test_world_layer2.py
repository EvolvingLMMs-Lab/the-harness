"""Layer 2 world state verification tests (rules 1.6, 1.7, 2.1-2.3, 3.4, 3.5, 3.7, 3.8, Section 10).

Uses a real stdlib ThreadingHTTPServer implementing the unified participant HTTP JSON + SSE
contract on an ephemeral loopback port with temporary directories only.
"""

from __future__ import annotations

import ast
import base64
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import secrets
import sys
import tempfile
import threading
import time
from typing import Any
import unittest
from urllib.parse import parse_qs, unquote, urlparse

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import Preempted, RequestCancellation, ed25519
from harness_agent.world import (
    APP_CAPABILITY_NAMES,
    DEFAULT_APPEARANCE_PARTS,
    SHOWCASE_CATALOG_NAME,
    TASK_LINK_CHILD_NAME,
    AgentWorldRuntime,
    AppClient,
    ChatModelBackend,
    ClockError,
    ExternalAgentBackend,
    ModelCall,
    ModelCancelledError,
    ModelOutput,
    PathError,
    PermissionPolicy,
    PermissionRule,
    ProgramSpec,
    QuotaExhaustedError,
    QuotaPolicy,
    WorldStoppedError,
)


# ---------------------------------------------------------------------------
# Real local Unified Contract HTTP JSON + SSE test App server (stdlib only)
# ---------------------------------------------------------------------------


class _UnifiedContractAppServer:
    """In-process real HTTP + SSE server matching 01-统一契约-App与参与者.md."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._participants: dict[str, dict[str, Any]] = {}
        self._tokens: dict[str, str] = {}
        self._challenges: dict[str, dict[str, Any]] = {}

        self._threads: dict[str, dict[str, Any]] = {}
        self._messages: dict[str, list[dict[str, Any]]] = {}
        self._moments: dict[str, dict[str, Any]] = {}
        self._calendar: dict[str, dict[str, Any]] = {}
        self._pages: dict[str, dict[str, Any]] = {}
        self._subscriptions: dict[str, dict[str, Any]] = {}
        self._showcase_items: dict[str, dict[str, Any]] = {}
        self._catalog_entries: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, dict[str, Any]] = {}

        self._terminal_acl: dict[str, str] = {}
        self._seq: int = 0
        self._events: list[tuple[dict[str, Any], set[str] | None]] = []
        self._subscribers: list[tuple[str, queue.Queue[dict[str, Any] | None]]] = []
        self._counter: int = 0
        self.request_count: int = 0
        self.request_log: list[tuple[str, str, str | None]] = []

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._httpd.daemon_threads = True
        host, port = self._httpd.server_address
        self.base_url = f"http://{host}:{port}"
        self._server_worker = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._server_worker.start()

    def close(self) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for _, q in subs:
            q.put(None)
        self._httpd.shutdown()
        self._httpd.server_close()
        self._server_worker.join(timeout=5.0)

    def _next_id(self, prefix: str) -> str:
        with self._lock:
            self._counter += 1
            return f"{prefix}_{self._counter}"

    def register_participant(
        self,
        participant_id: str,
        *,
        display_name: str | None = None,
        public_key: bytes | None = None,
    ) -> str:
        token = f"tok_{participant_id}_{secrets.token_hex(8)}"
        with self._lock:
            self._participants[participant_id] = {
                "participant_id": participant_id,
                "display_name": display_name or participant_id,
                "public_key": public_key,
                "status": "active",
            }
            self._tokens[token] = participant_id
        return token

    def set_terminal_policy(self, participant_id: str, decision: str) -> None:
        with self._lock:
            self._terminal_acl[participant_id] = decision

    def add_catalog_entry(self, entry_id: str, title: str, summary: str = "") -> dict[str, Any]:
        entry = {
            "id": entry_id,
            "entry_id": entry_id,
            "title": title,
            "summary": summary,
            "kind": "catalog_entry",
        }
        with self._lock:
            self._catalog_entries[entry_id] = entry
        return entry

    def emit_event(
        self,
        *,
        capability: str,
        event_type: str,
        actor_id: str,
        target: dict[str, Any],
        payload: dict[str, Any],
        visible_to: set[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            envelope = {
                "seq": self._seq,
                "event_id": f"evt_{self._seq}",
                "ts": time.time(),
                "capability": capability,
                "type": event_type,
                "actor_id": actor_id,
                "target": target,
                "payload": payload,
            }
            vis = set(visible_to) if visible_to is not None else None
            self._events.append((envelope, vis))
            for pid, q in list(self._subscribers):
                if vis is None or pid in vis:
                    q.put(envelope)
        return envelope

    def _authenticate(self, auth_header: str | None) -> str | None:
        if not auth_header or not auth_header.startswith("Bearer "):
            return None
        token = auth_header[7:].strip()
        with self._lock:
            return self._tokens.get(token)

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)

            def _send_error_json(
                self,
                status: int,
                code: str,
                message: str,
                *,
                approval_id: str | None = None,
            ) -> None:
                err: dict[str, Any] = {"code": code, "message": message}
                if approval_id is not None:
                    err["approval_id"] = approval_id
                body: dict[str, Any] = {"ok": False, "error": err}
                if approval_id is not None:
                    body["approval_id"] = approval_id
                self._send_json(status, body)

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

            def do_PATCH(self) -> None:
                self._dispatch("PATCH")

            def do_DELETE(self) -> None:
                self._dispatch("DELETE")

            def _dispatch(self, method: str) -> None:
                parsed = urlparse(self.path)
                path = parsed.path
                query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}

                # Public Ed25519 auth endpoints
                if method == "POST" and path == "/api/auth/challenge":
                    body = self._read_json()
                    pid = str(body.get("participant_id") or "")
                    with srv._lock:
                        srv.request_count += 1
                        srv.request_log.append((method, path, pid))
                        p = srv._participants.get(pid)
                        if p is None or not p.get("public_key"):
                            self._send_error_json(401, "unauthorized", "Participant has no public key")
                            return
                        cid = srv._next_id("chg")
                        nonce = secrets.token_bytes(32)
                        nonce_b64 = base64.b64encode(nonce).decode("ascii")
                        srv._challenges[cid] = {"participant_id": pid, "nonce": nonce}
                    self._send_json(200, {"challenge_id": cid, "participant_id": pid, "nonce_b64": nonce_b64})
                    return

                if method == "POST" and path == "/api/auth/token":
                    body = self._read_json()
                    cid = str(body.get("challenge_id") or "")
                    pid = str(body.get("participant_id") or "")
                    sig_b64 = str(body.get("signature_b64") or "")
                    with srv._lock:
                        srv.request_count += 1
                        srv.request_log.append((method, path, pid))
                        ch = srv._challenges.pop(cid, None)
                        p = srv._participants.get(pid)
                        if ch is None or p is None or ch["participant_id"] != pid or not p.get("public_key"):
                            self._send_error_json(401, "unauthorized", "Invalid challenge")
                            return
                        sig = base64.b64decode(sig_b64)
                        if not ed25519.verify(p["public_key"], ch["nonce"], sig):
                            self._send_error_json(401, "unauthorized", "Signature verification failed")
                            return
                        token = f"tok_ed_{pid}_{secrets.token_hex(8)}"
                        srv._tokens[token] = pid
                    self._send_json(200, {"token": token, "participant_id": pid})
                    return

                pid = srv._authenticate(self.headers.get("Authorization"))
                with srv._lock:
                    srv.request_count += 1
                    srv.request_log.append((method, path, pid))
                if pid is None:
                    self._send_error_json(401, "unauthorized", "Missing or invalid Bearer token")
                    return

                if method == "GET" and path == "/api/me":
                    self._send_json(200, {"participant_id": pid, "status": "active"})
                    return

                # SSE stream
                if method == "GET" and path == "/api/events/stream":
                    self._handle_sse(pid, query)
                    return

                if method == "GET" and path == "/api/events":
                    after = int(query.get("after") or 0)
                    with srv._lock:
                        items = [
                            ev
                            for ev, vis in srv._events
                            if ev["seq"] > after and (vis is None or pid in vis)
                        ]
                    self._send_json(200, {"items": items})
                    return

                body = self._read_json() if method in ("POST", "PATCH") else {}

                # Talk & Group
                if method == "POST" and path == "/api/talk/dm":
                    peer_id = str(body.get("peer_id") or "")
                    pair = tuple(sorted((pid, peer_id)))
                    tid = f"dm_{pair[0]}_{pair[1]}"
                    with srv._lock:
                        thread = srv._threads.get(tid)
                        if thread is None:
                            thread = {"id": tid, "thread_type": "dm", "members": list(pair)}
                            srv._threads[tid] = thread
                            srv._messages.setdefault(tid, [])
                    self._send_json(200, {"thread": thread})
                    return

                if method == "POST" and path == "/api/talk/create_group":
                    title = str(body.get("title") or "group")
                    members = sorted({pid, *[str(m) for m in (body.get("members") or [])]})
                    gid = srv._next_id("grp")
                    thread = {"id": gid, "thread_type": "group", "title": title, "members": members}
                    with srv._lock:
                        srv._threads[gid] = thread
                        srv._messages[gid] = []
                    self._send_json(200, {"thread": thread})
                    return

                if method == "GET" and path == "/api/talk/threads":
                    ttype = query.get("type", "all")
                    with srv._lock:
                        items = [
                            t
                            for t in srv._threads.values()
                            if pid in t["members"] and (ttype == "all" or t["thread_type"] == ttype)
                        ]
                    self._send_json(200, {"items": items})
                    return

                if method == "POST" and path == "/api/talk/send":
                    tid = str(body.get("thread_id") or "")
                    with srv._lock:
                        thread = srv._threads.get(tid)
                        if thread is None or pid not in thread["members"]:
                            self._send_error_json(403, "permission_denied", "Not a thread member")
                            return
                        mid = srv._next_id("msg")
                        msg = {
                            "id": mid,
                            "msg_id": mid,
                            "thread_id": tid,
                            "thread_type": thread["thread_type"],
                            "sender_id": pid,
                            "kind": str(body.get("kind") or "text"),
                            "text": body.get("text", ""),
                            "created_at": time.time(),
                        }
                        srv._messages.setdefault(tid, []).append(msg)
                        members = set(thread["members"])
                    cap = "group" if thread["thread_type"] == "group" else "talk"
                    srv.emit_event(
                        capability=cap,
                        event_type="talk.message.created",
                        actor_id=pid,
                        target={"kind": "thread", "id": tid, "parent_id": None},
                        payload=msg,
                        visible_to=members - {pid},
                    )
                    self._send_json(200, {"message": msg})
                    return

                if method == "GET" and path.startswith("/api/talk/threads/") and path.endswith("/messages"):
                    tid = unquote(path[len("/api/talk/threads/") : -len("/messages")])
                    with srv._lock:
                        thread = srv._threads.get(tid)
                        if thread is None or pid not in thread["members"]:
                            self._send_error_json(403, "permission_denied", "Not a thread member")
                            return
                        msgs = list(srv._messages.get(tid, []))
                    self._send_json(200, {"items": msgs})
                    return

                if method == "POST" and path == "/api/talk/thread_act":
                    tid = str(body.get("thread_id") or "")
                    action = str(body.get("action") or "")
                    with srv._lock:
                        thread = srv._threads.get(tid)
                        if thread is None:
                            thread = {"id": tid, "thread_type": "group", "title": tid, "members": []}
                            srv._threads[tid] = thread
                            srv._messages.setdefault(tid, [])
                        if action == "join_group":
                            if pid not in thread["members"]:
                                thread["members"].append(pid)
                        elif action == "leave_group":
                            thread["members"] = [m for m in thread["members"] if m != pid]
                    self._send_json(200, {"ok": True, "thread_id": tid, "action": action, "title": thread.get("title")})
                    return

                # Moments
                if method == "POST" and path == "/api/moments/publish":
                    mid = srv._next_id("mom")
                    item = {
                        "id": mid,
                        "author_id": pid,
                        "text": str(body.get("text") or ""),
                        "location": body.get("location"),
                        "likes": [],
                        "comments": [],
                        "created_at": time.time(),
                    }
                    with srv._lock:
                        srv._moments[mid] = item
                    srv.emit_event(
                        capability="moments",
                        event_type="moments.post.created",
                        actor_id=pid,
                        target={"kind": "moment", "id": mid, "parent_id": None},
                        payload=item,
                    )
                    self._send_json(200, {"moment": item})
                    return

                if method == "POST" and path == "/api/moments/comment":
                    mid = str(body.get("moment_id") or "")
                    with srv._lock:
                        mom = srv._moments.get(mid)
                        if mom is None:
                            self._send_error_json(404, "not_found", "Moment not found")
                            return
                        cid = srv._next_id("mc")
                        comment = {"id": cid, "author_id": pid, "text": str(body.get("text") or ""), "reply_to": body.get("reply_to")}
                        mom["comments"].append(comment)
                    self._send_json(200, {"comment": comment})
                    return

                if method == "POST" and path == "/api/moments/like":
                    mid = str(body.get("moment_id") or "")
                    with srv._lock:
                        mom = srv._moments.get(mid)
                        if mom is None:
                            self._send_error_json(404, "not_found", "Moment not found")
                            return
                        if pid in mom["likes"]:
                            mom["likes"].remove(pid)
                            liked = False
                        else:
                            mom["likes"].append(pid)
                            liked = True
                    self._send_json(200, {"moment_id": mid, "liked": liked})
                    return

                if method == "GET" and path == "/api/moments/feed":
                    author_filter = query.get("author_id")
                    with srv._lock:
                        items = [
                            m
                            for m in srv._moments.values()
                            if author_filter is None or m["author_id"] == author_filter
                        ]
                    self._send_json(200, {"items": items})
                    return

                # Calendar
                if method == "POST" and path == "/api/calendar/events":
                    eid = srv._next_id("cal")
                    ev = {
                        "id": eid,
                        "participant_id": pid,
                        "created_by": pid,
                        "title": str(body.get("title") or ""),
                        "start": str(body.get("start") or ""),
                        "end": str(body.get("end") or ""),
                        "all_day": bool(body.get("all_day", False)),
                        "notes": body.get("notes"),
                        "status": "confirmed",
                    }
                    with srv._lock:
                        srv._calendar[eid] = ev
                    self._send_json(200, {"event": ev})
                    return

                if method == "PATCH" and path.startswith("/api/calendar/events/"):
                    eid = unquote(path[len("/api/calendar/events/") :])
                    with srv._lock:
                        ev = srv._calendar.get(eid)
                        if ev is None:
                            self._send_error_json(404, "not_found", "Event not found")
                            return
                        ev.update(body)
                    self._send_json(200, {"event": ev})
                    return

                if method == "DELETE" and path.startswith("/api/calendar/events/"):
                    eid = unquote(path[len("/api/calendar/events/") :])
                    with srv._lock:
                        srv._calendar.pop(eid, None)
                    self._send_json(200, {"ok": True, "deleted": eid})
                    return

                if method == "GET" and path == "/api/calendar/events":
                    with srv._lock:
                        items = list(srv._calendar.values())
                    self._send_json(200, {"items": items})
                    return

                # Browser
                if method == "POST" and path == "/api/browser/open":
                    url = str(body.get("url") or "")
                    page_id = srv._next_id("page")
                    page = {
                        "id": page_id,
                        "page_id": page_id,
                        "url": url,
                        "title": f"Title for {url}",
                        "content": f"Body text of {url}",
                        "summary": f"Summary of {url}",
                    }
                    with srv._lock:
                        srv._pages[page_id] = page
                    self._send_json(200, {"page": page})
                    return

                if method == "POST" and path == "/api/browser/search":
                    q = str(body.get("query") or "")
                    self._send_json(
                        200,
                        {"items": [{"title": f"Result for {q}", "url": "https://example.test/doc", "snippet": q}]},
                    )
                    return

                if method == "GET" and path.startswith("/api/browser/pages/"):
                    page_id = unquote(path[len("/api/browser/pages/") :])
                    with srv._lock:
                        page = srv._pages.get(page_id)
                    if page is None:
                        self._send_error_json(404, "not_found", "Page not found")
                        return
                    self._send_json(200, {"page": page})
                    return

                if method == "POST" and path == "/api/browser/subscriptions":
                    sub_id = srv._next_id("sub")
                    sub = {"id": sub_id, "sub_id": sub_id, "url": str(body.get("url") or ""), "title": body.get("title") or "Feed"}
                    with srv._lock:
                        srv._subscriptions[sub_id] = sub
                    self._send_json(200, {"subscription": sub})
                    return

                if method == "DELETE" and path.startswith("/api/browser/subscriptions/"):
                    sub_id = unquote(path[len("/api/browser/subscriptions/") :])
                    with srv._lock:
                        srv._subscriptions.pop(sub_id, None)
                    self._send_json(200, {"ok": True, "removed": sub_id})
                    return

                # Terminal
                if method == "POST" and path == "/api/terminal/exec":
                    with srv._lock:
                        decision = srv._terminal_acl.get(pid, "allow")
                    if decision == "deny":
                        self._send_error_json(403, "permission_denied", "Terminal denied by policy")
                        return
                    if decision == "require_approval":
                        apr_id = srv._next_id("apr")
                        self._send_error_json(202, "approval_required", "Terminal requires approval", approval_id=apr_id)
                        return
                    exec_id = srv._next_id("exec")
                    cmd = str(body.get("command") or "")
                    self._send_json(
                        200,
                        {"exec_id": exec_id, "status": "ok", "exit_code": 0, "stdout": f"ran: {cmd}", "stderr": ""},
                    )
                    return

                # Showcase
                if method == "GET" and path == "/api/showcase/items":
                    with srv._lock:
                        items = list(srv._showcase_items.values())
                        catalog_obj = {
                            "id": "catalog_root",
                            "kind": "catalog",
                            "entries": list(srv._catalog_entries.values()),
                        }
                    self._send_json(200, {"items": [catalog_obj, *items]})
                    return

                if method == "POST" and path == "/api/showcase/items":
                    iid = srv._next_id("art")
                    item = {
                        "id": iid,
                        "kind": "artifact",
                        "author_id": pid,
                        "title": str(body.get("title") or ""),
                        "summary": body.get("summary") or "",
                        "content_type": body.get("content_type") or "text/plain",
                        "body": body.get("body") or "",
                        "comments": [],
                    }
                    with srv._lock:
                        srv._showcase_items[iid] = item
                    self._send_json(200, {"item": item})
                    return

                if method == "POST" and path.startswith("/api/showcase/items/") and path.endswith("/comments"):
                    iid = unquote(path[len("/api/showcase/items/") : -len("/comments")])
                    with srv._lock:
                        item = srv._showcase_items.get(iid)
                        if item is None:
                            self._send_error_json(404, "not_found", "Showcase item not found")
                            return
                        cid = srv._next_id("sc")
                        comment = {"id": cid, "author_id": pid, "text": str(body.get("text") or "")}
                        item["comments"].append(comment)
                    self._send_json(200, {"comment": comment})
                    return

                if method == "POST" and path.startswith("/api/showcase/catalog/") and path.endswith("/materialize"):
                    eid = unquote(path[len("/api/showcase/catalog/") : -len("/materialize")])
                    with srv._lock:
                        entry = srv._catalog_entries.get(eid)
                        if entry is None:
                            self._send_error_json(404, "not_found", "Catalog entry not found")
                            return
                        item = {
                            "id": eid,
                            "kind": "artifact",
                            "author_id": pid,
                            "title": entry["title"],
                            "summary": entry["summary"],
                            "action": body.get("action") or "install",
                            "comments": [],
                        }
                        srv._showcase_items[eid] = item
                    self._send_json(200, {"item": item})
                    return

                # Tasks
                if method == "POST" and path == "/api/tasks":
                    tid = srv._next_id("task")
                    task = {
                        "id": tid,
                        "creator_id": pid,
                        "assignee_id": body.get("assignee_id"),
                        "title": str(body.get("title") or ""),
                        "description": body.get("description") or "",
                        "target_ref": body.get("target_ref"),
                        "status": "open",
                    }
                    with srv._lock:
                        srv._tasks[tid] = task
                    srv.emit_event(
                        capability="tasks",
                        event_type="tasks.task.created",
                        actor_id=pid,
                        target={"kind": "task", "id": tid, "parent_id": None},
                        payload=task,
                    )
                    self._send_json(200, {"task": task})
                    return

                if method == "POST" and path.startswith("/api/tasks/") and path.endswith("/claim"):
                    tid = unquote(path[len("/api/tasks/") : -len("/claim")])
                    with srv._lock:
                        task = srv._tasks.get(tid)
                        if task is None:
                            self._send_error_json(404, "not_found", "Task not found")
                            return
                        task["assignee_id"] = pid
                        task["status"] = "claimed"
                    self._send_json(200, {"task": task})
                    return

                if method == "GET" and path == "/api/tasks":
                    with srv._lock:
                        items = list(srv._tasks.values())
                    self._send_json(200, {"items": items})
                    return

                self._send_error_json(404, "not_found", f"Unknown route {method} {path}")

            def _handle_sse(self, pid: str, query: dict[str, str]) -> None:
                last_hdr = self.headers.get("Last-Event-ID")
                after = int(last_hdr) if last_hdr and last_hdr.isdigit() else int(query.get("after") or 0)
                sub_q: queue.Queue[dict[str, Any] | None] = queue.Queue()
                with srv._lock:
                    backlog = [
                        ev
                        for ev, vis in srv._events
                        if ev["seq"] > after and (vis is None or pid in vis)
                    ]
                    sub_entry = (pid, sub_q)
                    srv._subscribers.append(sub_entry)

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(b": connected\n\n")
                    self.wfile.flush()
                    for ev in backlog:
                        frame = f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                        self.wfile.flush()
                    while True:
                        try:
                            ev = sub_q.get(timeout=0.5)
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            continue
                        if ev is None:
                            break
                        frame = f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(frame)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    with srv._lock:
                        if sub_entry in srv._subscribers:
                            srv._subscribers.remove(sub_entry)

        return Handler


@dataclass
class _FakeChatReply:
    text: str
    usage: dict[str, Any] = field(default_factory=dict)
    response_id: str | None = "resp_1"
    seconds: float = 0.01


class _FakeChatModel:
    def __init__(self, reply_text: str = "hello from chat model", tokens: int = 10) -> None:
        self.reply_text = reply_text
        self.tokens = tokens
        self.calls: int = 0
        self.last_system: str = ""
        self.last_messages: list[dict[str, Any]] = []

    def complete(self, system: str, messages: list[dict[str, Any]], *, cancellation=None) -> _FakeChatReply:
        if cancellation is not None:
            cancellation.check()
        self.calls += 1
        self.last_system = system
        self.last_messages = messages
        return _FakeChatReply(
            text=self.reply_text,
            usage={"input_tokens": self.tokens // 2, "output_tokens": self.tokens - self.tokens // 2, "cost_usd": 0.01},
        )


def _wait_until(predicate, *, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


# ---------------------------------------------------------------------------
# Layer 2 Contract Test Suite
# ---------------------------------------------------------------------------


class TestWorldLayer2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.app_server = _UnifiedContractAppServer()

    def tearDown(self) -> None:
        self.app_server.close()
        self._tmp.cleanup()

    def _new_runtime(
        self,
        *,
        world_id: str,
        participant_id: str,
        subdir: str,
        token: str | None = None,
        private_key: bytes | None = None,
        connect_app: bool = True,
        with_app_client: bool = True,
        model_backend=None,
        quota_policy: QuotaPolicy | None = None,
        initial_time: float = 1000.0,
        agent_appearance=None,
        agent_permissions=None,
        agent_clock_action=None,
        terminal_permissions=None,
        approval_decider=None,
        extra_handlers=None,
        extra_agent_programs=None,
    ) -> AgentWorldRuntime:
        client = None
        if with_app_client:
            if token is None and private_key is None:
                token = self.app_server.register_participant(participant_id)
            client = AppClient(
                self.app_server.base_url,
                participant_id,
                token=token,
                private_key=private_key,
                timeout=10.0,
                sse_timeout=10.0,
            )
        rt = AgentWorldRuntime(
            world_id=world_id,
            root_dir=self.tmp_dir / subdir,
            participant_id=participant_id,
            app_client=client,
            model_backend=model_backend,
            quota_policy=quota_policy,
            initial_time=initial_time,
            agent_appearance=agent_appearance,
            agent_permissions=agent_permissions,
            agent_clock_action=agent_clock_action,
            terminal_permissions=terminal_permissions,
            approval_decider=approval_decider,
            extra_handlers=extra_handlers,
            extra_agent_programs=extra_agent_programs,
        )
        self.addCleanup(rt.stop)
        rt.start(connect_app=connect_app)
        return rt

    # ------------------------------------------------------------------
    # 1.6 Top-level has exactly /App and /Agent; top-level creation; appearance permissions
    # ------------------------------------------------------------------

    def test_1_6_initial_top_level_has_only_app_and_agent(self) -> None:
        rt = self._new_runtime(
            world_id="w_1_6",
            participant_id="p_agent_1",
            subdir="w_1_6",
            agent_appearance=DEFAULT_APPEARANCE_PARTS,
            extra_agent_programs={
                "test_step": ProgramSpec(
                    name="test_step",
                    mode="script",
                    source=(
                        "p = args.get('payload', {})\n"
                        "result = ctx.call(p['path'], p['program'], p.get('args', {}))\n"
                    ),
                ),
            },
            agent_clock_action=None,
        )

        # 1. Top level has strictly 2 objects: App and Agent.
        top_objs = rt.world.adjacent_objects(None)
        self.assertEqual([obj.name for obj in top_objs], ["Agent", "App"])
        self.assertEqual(len(top_objs), 2)

        # 2. Initial components (/Agent/行为树, /Agent/黑板, /Agent/记忆) and appearance exist under /Agent as ordinary contained objects.
        agent_id = rt.world.resolve_path("/Agent")
        agent_child_names = {obj.name for obj in rt.world.adjacent_objects(agent_id)}
        self.assertEqual(agent_child_names, set(DEFAULT_APPEARANCE_PARTS) | {"行为树", "黑板", "记忆"})

        # 3. /Agent creates a new object at top level -> alongside /App and /Agent, contained by neither.
        # Drive /Agent through its own clock waiter using a second runtime with clock_action.
        rt2 = self._new_runtime(
            world_id="w_1_6_create",
            participant_id="p_agent_create",
            subdir="w_1_6_create",
            agent_appearance=DEFAULT_APPEARANCE_PARTS,
            agent_clock_action={
                "path": "/Agent",
                "program": "创建顶层对象",
                "args": {"name": "工作台", "data": {"kind": "note"}},
            },
        )
        rt2.advance_clock(1.0, raise_on_error=True)
        top_after = rt2.world.adjacent_objects(None)
        self.assertEqual(sorted(obj.name for obj in top_after), ["Agent", "App", "工作台"])
        bench = rt2.world.get_object_by_path("/工作台")
        self.assertIsNone(bench.parent_id)
        self.assertIsNone(bench.current_location)

        # 4. Appearance accessory permissions (supplement #5):
        #    External /App offering an accessory is denied by /Agent's default PermissionPolicy.
        offer_envelope = {
            "seq": 9001,
            "capability": "partner",
            "type": "partner.appearance.offered",
            "actor_id": "p_human",
            "target": {"kind": "partner", "id": "p_agent_1"},
            "payload": {"name": "太阳镜", "data": {"color": "black"}},
        }
        res_denied = rt.world.dispatch_event("app_external", offer_envelope)
        self.assertEqual(res_denied.records[0].status, "failed")
        self.assertEqual(res_denied.records[0].error["code"], "permission_denied")
        self.assertEqual(rt.world.get_object_by_path("/Agent").data["worn_accessories"], [])

        #    /Agent itself can always put on & update its own permissions (self always allowed).
        rt_perm = self._new_runtime(
            world_id="w_1_6_perm",
            participant_id="p_agent_perm",
            subdir="w_1_6_perm",
            agent_appearance=DEFAULT_APPEARANCE_PARTS,
            agent_clock_action=[
                {"path": "/Agent", "program": "戴上配饰", "args": {"name": "帽子", "data": {"style": "cap"}}},
                {
                    "path": "/Agent",
                    "program": "修改自身权限",
                    "args": {
                        "permissions": {
                            "default_read": "allow",
                            "default_execute": "allow",
                            "rules": [
                                {"operation": "execute", "program": "修改自身权限", "caller": "*", "decision": "deny"},
                                {"operation": "execute", "program": "戴上配饰", "caller": "/App", "decision": "allow"},
                            ],
                        }
                    },
                },
            ],
        )
        rt_perm.advance_clock(1.0, raise_on_error=True)
        self.assertIn("帽子", rt_perm.world.get_object_by_path("/Agent").data["worn_accessories"])
        self.assertEqual(rt_perm.world.get_object_by_path("/Agent/配饰/帽子").data["style"], "cap")

        #    Now /App offering an accessory is allowed by /Agent's updated policy!
        res_allowed = rt_perm.world.dispatch_event("app_external", offer_envelope, raise_on_error=True)
        self.assertEqual(res_allowed.records[0].status, "ok")
        self.assertIn("太阳镜", rt_perm.world.get_object_by_path("/Agent").data["worn_accessories"])
        self.assertEqual(rt_perm.world.get_object_by_path("/Agent/配饰/太阳镜").data["color"], "black")

    # ------------------------------------------------------------------
    # 1.7 Two Agents have isolated worlds and communicate solely via external App
    # ------------------------------------------------------------------

    def test_1_7_two_agents_isolated_worlds_communicate_only_via_app(self) -> None:
        # Agent A uses Bearer token; Agent B uses Ed25519 challenge-response authentication.
        tok_a = self.app_server.register_participant("agent_a")
        seed_b, pub_b = ed25519.generate()
        self.app_server.register_participant("agent_b", public_key=pub_b)

        rt_a = self._new_runtime(
            world_id="world_a",
            participant_id="agent_a",
            subdir="world_a",
            token=tok_a,
            agent_clock_action=[
                {"path": "/Agent", "program": "创建顶层对象", "args": {"name": "A私有对象", "data": {"secret": "only_in_a"}}},
                {
                    "path": "/App/聊天",
                    "program": "发一条消息",
                    "args": {"participant_id": "agent_b", "text": "你好 B，来自 A 的世界"},
                },
            ],
        )
        rt_b = self._new_runtime(
            world_id="world_b",
            participant_id="agent_b",
            subdir="world_b",
            private_key=seed_b,
        )

        # Agent A ticks its own clock -> creates /A私有对象 and sends DM to agent_b via external App.
        rt_a.advance_clock(1.0, raise_on_error=True)

        # Worlds are completely isolated: /A私有对象 exists only in world_a, never in world_b.
        self.assertEqual(rt_a.world.get_object_by_path("/A私有对象").data["secret"], "only_in_a")
        with self.assertRaises(PathError):
            rt_b.world.get_object_by_path("/A私有对象")

        # Message reaches agent_b's world solely via external App HTTP + SSE into /App/聊天/agent_a.
        arrived = _wait_until(
            lambda: _path_exists(rt_b, "/App/聊天/agent_a")
            and rt_b.world.get_object_by_path("/App/聊天/agent_a").data.get("message_count", 0) >= 1,
            timeout=5.0,
        )
        self.assertTrue(arrived, "Expected DM from agent_a to arrive in agent_b's world via SSE")
        conv_b = rt_b.world.get_object_by_path("/App/聊天/agent_a")
        msgs_b = rt_b.world.adjacent_objects(conv_b.object_id)
        self.assertEqual(len(msgs_b), 1)
        self.assertEqual(msgs_b[0].data["text"], "你好 B，来自 A 的世界")
        self.assertEqual(msgs_b[0].data["sender_id"], "agent_a")

    # ------------------------------------------------------------------
    # 2.1 Disconnecting App cuts all external events and network access
    # ------------------------------------------------------------------

    def test_2_1_disconnect_app_stops_all_external_events_and_network(self) -> None:
        tok_peer = self.app_server.register_participant("p_peer")
        peer_client = AppClient(self.app_server.base_url, "p_peer", token=tok_peer)
        peer_client.connect()
        self.addCleanup(peer_client.disconnect)

        rt = self._new_runtime(
            world_id="w_2_1",
            participant_id="p_agent",
            subdir="w_2_1",
        )

        # Connected: external DM arrives via SSE and creates message object.
        dm = peer_client.ensure_dm("p_agent")["thread"]
        peer_client.send_talk_message(dm["id"], text="first connected message")
        self.assertTrue(
            _wait_until(
                lambda: _path_exists(rt, "/App/聊天/p_peer")
                and rt.world.get_object_by_path("/App/聊天/p_peer").data.get("message_count", 0) == 1,
                timeout=5.0,
            )
        )

        # Disconnect App from this world.
        rt.disconnect_app()
        state_before = rt.world.state_bytes()
        ext_events_before = [e for e in rt.world.event_records() if e["category"] == "app_external"]
        req_count_before_calls = self.app_server.request_count

        # External App continues generating DM, moments, and task events.
        peer_client.send_talk_message(dm["id"], text="second disconnected message")
        peer_client.publish_moment("disconnected moment")
        peer_client.tasks_create("disconnected task")
        time.sleep(0.25)

        ext_events_after = [e for e in rt.world.event_records() if e["category"] == "app_external"]
        self.assertEqual(len(ext_events_after), len(ext_events_before))
        self.assertEqual(rt.world.state_bytes(), state_before)

        # Attempting Terminal exec or Browser open while disconnected fails immediately with zero network traffic.
        req_before_blocked = self.app_server.request_count
        rt_blocked = self._new_runtime(
            world_id="w_2_1_blocked",
            participant_id="p_agent_blocked",
            subdir="w_2_1_blocked",
            connect_app=False,
            agent_clock_action=[
                {"path": "/App/Terminal", "program": "执行一条命令", "args": {"command": "echo hi"}},
            ],
        )
        req_before_blocked = self.app_server.request_count
        res_term = rt_blocked.advance_clock(1.0)
        self.assertEqual(res_term.records[0].status, "failed")
        self.assertEqual(res_term.records[0].error["code"], "app_disconnected")
        self.assertEqual(self.app_server.request_count, req_before_blocked)

        rt_blocked_browser = self._new_runtime(
            world_id="w_2_1_browser",
            participant_id="p_agent_browser",
            subdir="w_2_1_browser",
            connect_app=False,
            agent_clock_action=[
                {"path": "/App/浏览器", "program": "打开网址", "args": {"url": "https://example.test"}},
            ],
        )
        req_before_browser = self.app_server.request_count
        res_browser = rt_blocked_browser.advance_clock(1.0)
        self.assertEqual(res_browser.records[0].status, "failed")
        self.assertEqual(res_browser.records[0].error["code"], "app_disconnected")
        self.assertEqual(self.app_server.request_count, req_before_browser)
        self.assertGreaterEqual(req_count_before_calls, 1)

    # ------------------------------------------------------------------
    # 2.2 All 8 capabilities under /App & Section 10 programs end-to-end
    # ------------------------------------------------------------------

    def test_2_2_app_eight_capabilities_and_section10_programs(self) -> None:
        self.app_server.register_participant("p_peer_2")
        self.app_server.add_catalog_entry("pkg_alpha", "Alpha Tool", "Installable tool alpha")
        self.app_server.add_catalog_entry("pkg_beta", "Beta Tool", "Installable tool beta")

        # Seed a moment authored by p_peer_2 so Agent can read author_id and DM them via /App/聊天.
        tok_peer2 = self.app_server.register_participant("p_peer_2")
        peer2 = AppClient(self.app_server.base_url, "p_peer_2", token=tok_peer2)
        peer2.connect()
        self.addCleanup(peer2.disconnect)
        seeded_moment = peer2.publish_moment("hello from peer2")["moment"]
        seeded_group = peer2.create_group("Team Group", ["p_peer_2"])["thread"]

        approval_state = {"approved": False}

        def decider(caller_id, target_view, program_name, args):
            return approval_state["approved"]

        rt = self._new_runtime(
            world_id="w_2_2",
            participant_id="p_agent_2",
            subdir="w_2_2",
            terminal_permissions=PermissionPolicy(
                default_read="allow",
                default_execute="allow",
                rules=(PermissionRule(operation="execute", program="执行一条命令", caller="*", decision="require_approval"),),
            ),
            approval_decider=decider,
            extra_agent_programs={
                "on_clock_step": ProgramSpec(
                    name="on_clock_step",
                    mode="script",
                    source=(
                        "if not ctx.read_data('driver_ready', False):\n"
                        "    ctx.register_wait('app_external', 'run_step', event_type='driver')\n"
                        "    ctx.write_data('driver_ready', True)\n"
                        "result = True\n"
                    ),
                ),
                "run_step": ProgramSpec(
                    name="run_step",
                    mode="script",
                    source=(
                        "p = args.get('payload', {})\n"
                        "result = ctx.call(p['path'], p['program'], p.get('args', {}))\n"
                    ),
                ),
            },
        )
        rt.advance_clock(1.0, raise_on_error=True)

        def agent_call(path: str, program: str, call_args: dict[str, Any] | None = None, *, raise_on_error: bool = True):
            res = rt.world.dispatch_event(
                "app_external",
                {"type": "driver", "path": path, "program": program, "args": call_args or {}},
                raise_on_error=raise_on_error,
            )
            for rec in res.records:
                if rec.target_path == "/Agent" and rec.program_name == "run_step":
                    return rec
            raise AssertionError("No run_step execution record found")

        # 0. Verify /App contains strictly the 8 capability objects and exact Section 10 programs.
        app_id = rt.world.resolve_path("/App")
        cap_objs = rt.world.adjacent_objects(app_id)
        self.assertEqual(set(o.name for o in cap_objs), set(APP_CAPABILITY_NAMES))
        self.assertEqual(len(cap_objs), 8)

        expected_programs = {
            "/App/聊天": ("sync_event", "发一条消息", "读消息"),
            "/App/群聊": ("sync_event", "加入", "发一条消息", "读消息", "退出"),
            "/App/朋友圈": ("sync_event", "发一条", "点赞", "评论", "读"),
            "/App/日历": ("sync_event", "修改", "创建日程", "删除", "读"),
            "/App/浏览器": ("sync_event", "取消订阅", "打开网址", "搜索", "添加订阅", "读页面"),
            "/App/Terminal": ("sync_event", "执行一条命令"),
            "/App/展示": ("sync_event", "发布", "安装或打开清单项", "评论", "读"),
            "/App/任务": ("sync_event", "创建任务", "读", "领取"),
        }
        for cap_path, expected in expected_programs.items():
            cid = rt.world.resolve_path(cap_path)
            self.assertEqual(rt.world.list_programs(cid), tuple(sorted(expected)), f"Program mismatch on {cap_path}")

        # Verify Terminal starts empty and Showcase starts with only the single catalog object.
        self.assertEqual(rt.world.adjacent_objects(rt.world.resolve_path("/App/Terminal")), ())
        showcase_children = rt.world.adjacent_objects(rt.world.resolve_path("/App/展示"))
        self.assertEqual([c.name for c in showcase_children], [SHOWCASE_CATALOG_NAME])

        # 1. /App/聊天: send 3 consecutive messages -> 3 message child objects.
        for idx in range(1, 4):
            rec = agent_call("/App/聊天", "发一条消息", {"participant_id": "p_peer_2", "text": f"msg {idx}"})
            self.assertEqual(rec.status, "ok")
        conv_id = rt.world.resolve_path("/App/聊天/p_peer_2")
        self.assertEqual(len(rt.world.adjacent_objects(conv_id)), 3)
        read_dm = agent_call("/App/聊天", "读消息", {"participant_id": "p_peer_2"})
        self.assertEqual(len(read_dm.result["messages"]), 3)

        # 2. /App/群聊: join -> send -> read -> leave.
        gid = seeded_group["id"]
        agent_call("/App/群聊", "加入", {"group_id": gid})
        agent_call("/App/群聊", "发一条消息", {"group_id": gid, "text": "hello group"})
        read_grp = agent_call("/App/群聊", "读消息", {"group_id": gid})
        self.assertEqual(len(read_grp.result["messages"]), 1)
        agent_call("/App/群聊", "退出", {"group_id": gid})
        self.assertFalse(rt.world.get_object_by_path(f"/App/群聊/{gid}").data["joined"])

        # 3. /App/朋友圈: read -> comment -> like -> publish -> DM post author directly via /App/聊天.
        feed_rec = agent_call("/App/朋友圈", "读")
        self.assertTrue(any(m["id"] == seeded_moment["id"] for m in feed_rec.result["items"]))
        post_view = rt.world.get_object_by_path(f"/App/朋友圈/{seeded_moment['id']}")
        self.assertEqual(post_view.data["author_id"], "p_peer_2")
        agent_call("/App/朋友圈", "评论", {"moment_id": seeded_moment["id"], "text": "nice post"})
        agent_call("/App/朋友圈", "点赞", {"moment_id": seeded_moment["id"]})
        agent_call("/App/朋友圈", "发一条", {"text": "agent own moment"})
        # Follow author_id directly to /App/聊天 (no special branch).
        agent_call("/App/聊天", "发一条消息", {"participant_id": post_view.data["author_id"], "text": "saw your moment"})
        self.assertEqual(len(rt.world.adjacent_objects(conv_id)), 4)

        # 4. /App/日历: create -> update -> read -> delete.
        cal_created = agent_call(
            "/App/日历",
            "创建日程",
            {"title": "Standup", "start": "2026-12-30T09:00:00Z", "end": "2026-12-30T09:30:00Z"},
        )
        cal_id = cal_created.result["event"]["id"]
        self.assertEqual(rt.world.get_object_by_path(f"/App/日历/{cal_id}").data["title"], "Standup")
        agent_call("/App/日历", "修改", {"event_id": cal_id, "title": "Standup Revised"})
        self.assertEqual(rt.world.get_object_by_path(f"/App/日历/{cal_id}").data["title"], "Standup Revised")
        cal_list = agent_call("/App/日历", "读")
        self.assertEqual(len(cal_list.result["items"]), 1)
        agent_call("/App/日历", "删除", {"event_id": cal_id})
        self.assertFalse(_path_exists(rt, f"/App/日历/{cal_id}"))

        # 5. /App/浏览器: open -> search -> read_page -> add_subscription -> remove_subscription.
        opened = agent_call("/App/浏览器", "打开网址", {"url": "https://example.test/page1"})
        page_id = opened.result["page"]["id"]
        self.assertTrue(_path_exists(rt, f"/App/浏览器/{page_id}"))
        searched = agent_call("/App/浏览器", "搜索", {"query": "world kernel"})
        self.assertEqual(len(searched.result["results"]), 1)
        read_page = agent_call("/App/浏览器", "读页面", {"page_id": page_id})
        self.assertIn("https://example.test/page1", read_page.result["page"]["content"])
        sub_added = agent_call("/App/浏览器", "添加订阅", {"url": "https://example.test/rss.xml", "title": "News"})
        sub_id = sub_added.result["subscription"]["id"]
        self.assertTrue(_path_exists(rt, f"/App/浏览器/{sub_id}"))
        agent_call("/App/浏览器", "取消订阅", {"sub_id": sub_id})
        self.assertFalse(_path_exists(rt, f"/App/浏览器/{sub_id}"))

        # 6. /App/Terminal: object-level PermissionPolicy require_approval -> denied, then approved -> executes.
        term_denied = agent_call("/App/Terminal", "执行一条命令", {"command": "echo test"}, raise_on_error=False)
        self.assertEqual(term_denied.status, "failed")
        self.assertEqual(term_denied.error["code"], "approval_required")

        approval_state["approved"] = True
        term_ok = agent_call("/App/Terminal", "执行一条命令", {"command": "echo test"})
        self.assertEqual(term_ok.status, "ok")
        self.assertEqual(term_ok.result["stdout"], "ran: echo test")

        # Also verify external App 403 / 202 mapping through AppClient.
        self.app_server.set_terminal_policy("p_agent_2", "deny")
        term_http_denied = agent_call("/App/Terminal", "执行一条命令", {"command": "echo blocked"}, raise_on_error=False)
        self.assertEqual(term_http_denied.status, "failed")
        self.assertEqual(term_http_denied.error["code"], "permission_denied")
        self.app_server.set_terminal_policy("p_agent_2", "require_approval")
        term_http_202 = agent_call("/App/Terminal", "执行一条命令", {"command": "echo need_apr"}, raise_on_error=False)
        self.assertEqual(term_http_202.status, "failed")
        self.assertEqual(term_http_202.error["code"], "approval_required")
        self.assertIn("approval_id", term_http_202.error["details"])
        self.app_server.set_terminal_policy("p_agent_2", "allow")

        # 7. /App/展示: publish, read (catalog stays one single object), comment, materialize creates individual object.
        pub_art = agent_call("/App/展示", "发布", {"title": "My Sketch", "body": "svg"})
        art_id = pub_art.result["item"]["id"]
        agent_call("/App/展示", "评论", {"item_id": art_id, "text": "great work"})
        agent_call("/App/展示", "读")
        # Catalog items pkg_alpha / pkg_beta are listed inside /App/展示/可安装清单, NOT individual objects yet.
        catalog_view = rt.world.get_object_by_path(f"/App/展示/{SHOWCASE_CATALOG_NAME}")
        self.assertEqual(len(catalog_view.data["entries"]), 2)
        self.assertFalse(_path_exists(rt, "/App/展示/pkg_alpha"))
        self.assertFalse(_path_exists(rt, "/App/展示/pkg_beta"))
        # Materializing pkg_alpha creates /App/展示/pkg_alpha as an independent object (supplement #9).
        agent_call("/App/展示", "安装或打开清单项", {"entry_id": "pkg_alpha", "action": "install"})
        self.assertTrue(_path_exists(rt, "/App/展示/pkg_alpha"))
        self.assertFalse(_path_exists(rt, "/App/展示/pkg_beta"))

        # 8. /App/任务: create task with link to /App/浏览器 -> claim -> read -> move through link in 1 step!
        task_created = agent_call(
            "/App/任务",
            "创建任务",
            {"title": "Check Docs", "target_ref": {"capability": "browser"}},
        )
        task_id = task_created.result["task"]["id"]
        agent_call("/App/任务", "领取", {"task_id": task_id})
        task_list = agent_call("/App/任务", "读")
        self.assertEqual(len(task_list.result["items"]), 1)

        link_view = rt.world.get_object_by_path(f"/App/任务/{task_id}/{TASK_LINK_CHILD_NAME}")
        self.assertEqual(link_view.link_target, rt.world.resolve_path("/App/浏览器"))

        # Agent moves: / -> /App -> /App/任务 -> /App/任务/<task_id> -> via link directly to /App/浏览器 in one step!
        agent_call("/Agent", "移动", {"target": "App"})
        agent_call("/Agent", "移动", {"target": "任务"})
        agent_call("/Agent", "移动", {"target": task_id})
        move_link = agent_call("/Agent", "移动", {"target": TASK_LINK_CHILD_NAME})
        self.assertEqual(move_link.result["current_location_path"], "/App/浏览器")

    # ------------------------------------------------------------------
    # 2.3 Human and peer Agent share the exact same protocol with zero special branches
    # ------------------------------------------------------------------

    def test_2_3_owner_and_peer_agent_same_protocol_no_special_branch(self) -> None:
        tok_human = self.app_server.register_participant("p_human")
        tok_peer = self.app_server.register_participant("p_agent_b")
        c_human = AppClient(self.app_server.base_url, "p_human", token=tok_human)
        c_peer = AppClient(self.app_server.base_url, "p_agent_b", token=tok_peer)
        c_human.connect()
        c_peer.connect()
        self.addCleanup(c_human.disconnect)
        self.addCleanup(c_peer.disconnect)

        rt = self._new_runtime(
            world_id="w_2_3",
            participant_id="p_agent_target",
            subdir="w_2_3",
        )

        # Send identical message from human participant and from peer agent participant.
        def _peer_synced_and_decided(peer_path: str) -> bool:
            if not _path_exists(rt, peer_path):
                return False
            if rt.world.get_object_by_path(peer_path).data.get("message_count", 0) != 1:
                return False
            recs = rt.world.execution_records()
            append_seqs = [
                r.seq for r in recs if r.target_path == peer_path and r.program_name == "追加消息" and r.status == "ok"
            ]
            if not append_seqs:
                return False
            last_append = max(append_seqs)
            return any(
                r.seq > last_append
                and r.target_path == "/Agent"
                and r.program_name == "on_local_field"
                and r.status == "ok"
                for r in recs
            )

        dm_h = c_human.ensure_dm("p_agent_target")["thread"]
        c_human.send_talk_message(dm_h["id"], text="same hello")
        self.assertTrue(_wait_until(lambda: _peer_synced_and_decided("/App/聊天/p_human"), timeout=5.0))
        recs_after_human = rt.world.execution_records()

        dm_b = c_peer.ensure_dm("p_agent_target")["thread"]
        c_peer.send_talk_message(dm_b["id"], text="same hello")
        self.assertTrue(_wait_until(lambda: _peer_synced_and_decided("/App/聊天/p_agent_b"), timeout=5.0))
        recs_after_peer = rt.world.execution_records()

        def _normalized_trace(records):
            out = []
            for r in records:
                if r.reason == "boot":
                    continue
                path = r.target_path.replace("p_human", "<PEER>").replace("p_agent_b", "<PEER>")
                out.append((path, r.program_name, r.status))
            return out

        human_trace = _normalized_trace(recs_after_human)
        peer_trace = _normalized_trace(recs_after_peer[len(recs_after_human) :])
        self.assertEqual(human_trace, peer_trace)
        self.assertIn(("/App", "on_external_event", "ok"), human_trace)
        self.assertIn(("/App/聊天", "sync_event", "ok"), human_trace)
        self.assertIn(("/App/聊天/<PEER>", "追加消息", "ok"), human_trace)

        # AST scan of packages/agent/harness_agent/world/*.py: zero special-identity protocol branches.
        world_dir = _ROOT / "packages" / "agent" / "harness_agent" / "world"
        forbidden_identity_tokens = {"owner", "from_owner", "_owner"}
        for py_file in sorted(world_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        node.value,
                        forbidden_identity_tokens,
                        f"Special-identity literal {node.value!r} found in {py_file.name}:{node.lineno}",
                    )
                    if py_file.name != "execution.py":
                        self.assertNotEqual(
                            node.value,
                            "main",
                            f"Forbidden 'main' literal found in {py_file.name}:{node.lineno}",
                        )

    # ------------------------------------------------------------------
    # 3.4 WorldClock is not an object and does not pass through App
    # ------------------------------------------------------------------

    def test_3_4_world_clock_not_object_and_not_via_app(self) -> None:
        rt = self._new_runtime(
            world_id="w_3_4",
            participant_id="p_agent_clock",
            subdir="w_3_4",
            connect_app=False,
            initial_time=5000.0,
            extra_agent_programs={
                "on_clock_step": ProgramSpec(
                    name="on_clock_step",
                    mode="script",
                    source=(
                        "ticks = args['ticks']\n"
                        "if ticks == 1:\n"
                        "    ctx.create_top_level('计数器', data={'count': 0}, programs={\n"
                        "        'inc': ProgramSpec(name='inc', mode='script', source=\"c = ctx.read_data('count', 0) + 1\\nctx.write_data('count', c)\\nresult = c\")\n"
                        "    })\n"
                        "    result = 'created'\n"
                        "else:\n"
                        "    result = ctx.call('/计数器', 'inc')\n"
                    ),
                ),
            },
        )

        # Clock is not an object and cannot be addressed by any path.
        all_names = {obj.name.lower() for obj in rt.world.list_objects()}
        self.assertNotIn("clock", all_names)
        self.assertNotIn("时钟", all_names)
        with self.assertRaises(PathError):
            rt.world.resolve_path("/Clock")
        with self.assertRaises(PathError):
            rt.world.resolve_path("/时钟")

        # Monotonic validation.
        with self.assertRaises(ClockError):
            rt.advance_clock(0.0)
        with self.assertRaises(ClockError):
            rt.advance_clock(-5.0)
        with self.assertRaises(ClockError):
            rt.advance_clock_to(5000.0)

        # Even with App disconnected, advancing the clock produces 'clock' events and drives /Agent.
        self.assertFalse(rt.app_client.connected)
        req_before = self.app_server.request_count
        r1 = rt.advance_clock(10.0, raise_on_error=True)
        self.assertEqual(r1.category, "clock")
        self.assertEqual(rt.clock.now(), 5010.0)
        self.assertTrue(_path_exists(rt, "/计数器"))

        r2 = rt.advance_clock_to(5025.0, raise_on_error=True)
        self.assertEqual(r2.category, "clock")
        self.assertEqual(rt.clock.now(), 5025.0)
        self.assertEqual(rt.world.get_object_by_path("/计数器").data["count"], 1)

        # Zero App HTTP traffic and /App/日历 remains untouched (clock != calendar).
        self.assertEqual(self.app_server.request_count, req_before)
        self.assertEqual(rt.world.adjacent_objects(rt.world.resolve_path("/App/日历")), ())

    # ------------------------------------------------------------------
    # 3.5 Initial boot, persistent waiting, and concurrent execution of /App and /Agent
    # ------------------------------------------------------------------

    def test_3_5_boot_persistent_wait_and_concurrent_execution(self) -> None:
        barrier = threading.Barrier(2, timeout=5.0)
        both_entered = threading.Event()
        errors: list[BaseException] = []

        def concurrent_app_sync(ctx, args):
            barrier.wait()
            both_entered.set()
            ctx.write_data("concurrent_mark", "app_done")
            return {"ok": True}

        def concurrent_agent_step(ctx, args):
            barrier.wait()
            both_entered.set()
            ctx.write_data("concurrent_mark", "agent_done")
            return {"ok": True}

        rt = self._new_runtime(
            world_id="w_3_5",
            participant_id="p_agent_3_5",
            subdir="w_3_5",
            connect_app=False,
            extra_handlers={
                "app.terminal.sync_event": concurrent_app_sync,
                "test.concurrent_agent_step": concurrent_agent_step,
            },
            extra_agent_programs={
                "on_clock_step": ProgramSpec(
                    name="on_clock_step",
                    mode="handler",
                    handler="test.concurrent_agent_step",
                ),
            },
        )

        # Verify boot executed /App:boot and /Agent:boot once and registered persistent waiters.
        boot_recs = [r for r in rt.world.execution_records() if r.reason == "boot"]
        self.assertEqual([(r.target_path, r.program_name) for r in boot_recs], [("/App", "boot"), ("/Agent", "boot")])
        waiters = rt.world.list_waiters()
        self.assertEqual(
            {(rt.world.canonical_path(w.object_id), w.category) for w in waiters},
            {("/App", "app_external"), ("/Agent", "clock"), ("/Agent", "signal")},
        )

        # While idle (no events), state_bytes() stays byte-for-byte identical.
        idle_before = rt.world.state_bytes()
        time.sleep(0.05)
        self.assertEqual(rt.world.state_bytes(), idle_before)

        # Run /App external event and /Agent clock event concurrently; Barrier(2) only passes if both run simultaneously!
        def run_app() -> None:
            try:
                rt.world.dispatch_event(
                    "app_external",
                    {"capability": "terminal", "type": "terminal.exec.finished", "payload": {}},
                    raise_on_error=True,
                )
            except BaseException as exc:
                errors.append(exc)

        def run_agent() -> None:
            try:
                rt.advance_clock(1.0, raise_on_error=True)
            except BaseException as exc:
                errors.append(exc)

        t1 = threading.Thread(target=run_app)
        t2 = threading.Thread(target=run_agent)
        t1.start()
        t2.start()
        t1.join(timeout=6.0)
        t2.join(timeout=6.0)

        self.assertEqual(errors, [])
        self.assertTrue(both_entered.is_set(), "/App and /Agent programs must execute concurrently")
        self.assertEqual(rt.world.get_object_by_path("/App/Terminal").data["concurrent_mark"], "app_done")
        self.assertEqual(rt.world.get_object_by_path("/Agent").data["concurrent_mark"], "agent_done")

        # After finishing, all three waiters remain registered for subsequent events.
        self.assertEqual(len(rt.world.list_waiters()), 3)

    # ------------------------------------------------------------------
    # 3.7 WorldModel is not an object, does not pass through App, supports ChatModel & external agent
    # ------------------------------------------------------------------

    def test_3_7_model_not_object_and_external_agent_as_function(self) -> None:
        fake_chat = _FakeChatModel(reply_text="chat model answer", tokens=24)
        rt_chat = self._new_runtime(
            world_id="w_3_7_chat",
            participant_id="p_agent_chat",
            subdir="w_3_7_chat",
            connect_app=False,
            model_backend=ChatModelBackend(fake_chat, default_system="sys"),
            quota_policy=QuotaPolicy(unit="tokens", limit=100.0),
        )

        created_views: list[str] = []
        rt_chat.world.on_object_created(lambda v: created_views.append(v.path))

        # Model is not in the object tree and cannot be resolved by path.
        all_names = {obj.name.lower() for obj in rt_chat.world.list_objects()}
        self.assertNotIn("model", all_names)
        self.assertNotIn("模型", all_names)
        with self.assertRaises(PathError):
            rt_chat.world.resolve_path("/Model")

        # Disconnected App does not block model execution (zero App HTTP traffic).
        req_before = self.app_server.request_count
        state_before = rt_chat.world.state_bytes()
        out = rt_chat.execute_model({"prompt": "analyze state"})
        self.assertEqual(out.text, "chat model answer")
        self.assertEqual(out.usage["tokens"], 24.0)
        self.assertEqual(self.app_server.request_count, req_before)
        self.assertEqual(created_views, [])
        self.assertEqual(rt_chat.world.state_bytes(), state_before)

        # External agent (e.g. Claude Code / Codex) wrapped as a single model function (supplement #7).
        def external_runner(context, *, cancellation=None):
            if cancellation is not None:
                cancellation.check()
            return ModelOutput(
                text=f"external solved: {context['goal']}",
                calls=(ModelCall(path="/App/聊天", program_name="发一条消息", args={"participant_id": "p_1", "text": "done"}),),
                usage={"calls": 1.0, "tokens": 50.0},
            )

        rt_ext = self._new_runtime(
            world_id="w_3_7_ext",
            participant_id="p_agent_ext",
            subdir="w_3_7_ext",
            connect_app=False,
            model_backend=ExternalAgentBackend(external_runner, agent_name="codex"),
            quota_policy=QuotaPolicy(unit="calls", limit=5.0),
        )
        ext_out = rt_ext.execute_model({"goal": "refactor module"})
        self.assertEqual(ext_out.text, "external solved: refactor module")
        self.assertEqual(ext_out.metadata["backend"], "codex")
        self.assertEqual(len(ext_out.calls), 1)
        self.assertEqual(ext_out.calls[0].path, "/App/聊天")

    # ------------------------------------------------------------------
    # 3.8 Quota limit, recovery, cancellation, and world stop operator controls
    # ------------------------------------------------------------------

    def test_3_8_quota_limit_recovery_and_operator_controls(self) -> None:
        call_count = 0

        def counting_runner(context, *, cancellation=None):
            nonlocal call_count
            if cancellation is not None:
                cancellation.check()
            call_count += 1
            return ModelOutput(text=f"reply_{call_count}", usage={"calls": 1.0, "tokens": 10.0})

        rt = self._new_runtime(
            world_id="w_3_8",
            participant_id="p_agent_quota",
            subdir="w_3_8",
            connect_app=False,
            initial_time=100.0,
            model_backend=ExternalAgentBackend(counting_runner),
            quota_policy=QuotaPolicy(unit="tokens", limit=20.0, window_seconds=60.0),
        )

        # Two executions consume 20 tokens (limit reached).
        self.assertEqual(rt.execute_model("q1").text, "reply_1")
        self.assertEqual(rt.execute_model("q2").text, "reply_2")
        self.assertEqual(call_count, 2)

        # Third execution rejected immediately; backend call count remains 2.
        with self.assertRaises(QuotaExhaustedError):
            rt.execute_model("q3")
        self.assertEqual(call_count, 2)

        # Window recovery via WorldClock restores quota automatically.
        rt.advance_clock(60.0, raise_on_error=True)
        self.assertEqual(rt.execute_model("q3_after_window").text, "reply_3")
        self.assertEqual(call_count, 3)

        # Exhaust again, then operator adjusts limit / replenishes without touching objects or App.
        self.assertEqual(rt.execute_model("q4").text, "reply_4")
        with self.assertRaises(QuotaExhaustedError):
            rt.execute_model("q5_blocked")

        state_before_op = rt.world.state_bytes()
        req_before_op = self.app_server.request_count
        rt.set_quota(30.0)
        self.assertEqual(rt.execute_model("q5_after_limit").text, "reply_5")
        rt.replenish_quota()
        self.assertEqual(rt.quota.snapshot().used, 0.0)
        self.assertEqual(rt.world.state_bytes(), state_before_op)
        self.assertEqual(self.app_server.request_count, req_before_op)

        # Operator mid-flight cancellation stops model execution without mutating world objects.
        started = threading.Event()
        cancel_exc: list[BaseException] = []

        def blocking_runner(context, *, cancellation: RequestCancellation | None = None):
            started.set()
            assert cancellation is not None
            while not cancellation.event.wait(0.01):
                pass
            raise Preempted()

        rt_cancel = self._new_runtime(
            world_id="w_3_8_cancel",
            participant_id="p_agent_cancel",
            subdir="w_3_8_cancel",
            connect_app=False,
            model_backend=ExternalAgentBackend(blocking_runner),
            quota_policy=QuotaPolicy(unit="calls", limit=5.0),
        )
        state_before_cancel = rt_cancel.world.state_bytes()

        def run_model() -> None:
            try:
                rt_cancel.execute_model("long task")
            except BaseException as exc:
                cancel_exc.append(exc)

        worker = threading.Thread(target=run_model)
        worker.start()
        self.assertTrue(started.wait(timeout=3.0))
        cancelled_n = rt_cancel.cancel_model_execution()
        self.assertEqual(cancelled_n, 1)
        worker.join(timeout=3.0)
        self.assertEqual(len(cancel_exc), 1)
        self.assertIsInstance(cancel_exc[0], ModelCancelledError)
        self.assertEqual(rt_cancel.world.state_bytes(), state_before_cancel)

        # Operator stop() halts the world cleanly and leaves state_bytes() byte-for-byte identical.
        state_before_stop = rt.world.state_bytes()
        rt.stop()
        self.assertTrue(rt.stopped)
        self.assertEqual(rt.world.state_bytes(), state_before_stop)
        with self.assertRaises(WorldStoppedError):
            rt.advance_clock(1.0)
        with self.assertRaises(WorldStoppedError):
            rt.execute_model("after stop")

    # ------------------------------------------------------------------
    # Reload persistence & Section 0 terminology hygiene
    # ------------------------------------------------------------------

    def test_reload_persistence_and_section0_terminology(self) -> None:
        rt1 = self._new_runtime(
            world_id="w_reload",
            participant_id="p_reload",
            subdir="w_reload",
            connect_app=False,
        )
        rt1.advance_clock(5.0, raise_on_error=True)
        digest_before = rt1.world.state_digest()
        rt1.stop()

        # Re-open from disk: does not re-boot and preserves state byte-for-byte.
        rt2 = AgentWorldRuntime(
            world_id="w_reload",
            root_dir=self.tmp_dir / "w_reload",
            participant_id="p_reload",
        )
        self.addCleanup(rt2.stop)
        boot_recs = rt2.start(connect_app=False)
        self.assertEqual(boot_recs, ())
        self.assertEqual(rt2.world.state_digest(), digest_before)
        self.assertEqual([o.name for o in rt2.world.adjacent_objects(None)], ["Agent", "App"])

        # Section 0 forbidden vocabulary scan across world/ and this test file.
        forbidden = (
            "\u9999",
            "\u723d",
            "\u4fe1\u606f\u7d20",
            "\u7ebf",
            "\u8dd1",
            "\u7269",
            "\u73a9\u5177",
        )
        scan_paths = [
            *sorted((_ROOT / "packages" / "agent" / "harness_agent" / "world").glob("*.py")),
            Path(__file__).resolve(),
        ]
        for path in scan_paths:
            text = path.read_text(encoding="utf-8")
            for term in forbidden:
                self.assertNotIn(term, text, f"Forbidden Section 0 term {term!r} found in {path.name}")

    def test_layer1_symmetry_preserved(self) -> None:
        # Verify world kernel modules remain free of hardcoded App/Agent/Terminal/owner branches.
        world_dir = _ROOT / "packages" / "agent" / "harness_agent" / "world"
        kernel_files = ("world.py", "location.py", "permissions.py", "execution.py", "object.py")
        forbidden_kernel_literals = {"App", "Agent", "Terminal", "owner"}
        for fname in kernel_files:
            path = world_dir / fname
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        node.value,
                        forbidden_kernel_literals,
                        f"Kernel symmetry violation {node.value!r} in {fname}:{node.lineno}",
                    )

    def test_concurrent_write_and_sse_sync_idempotent(self) -> None:
        # Regression test: concurrent write calls and SSE sync_event for the same object ID
        # across all capabilities must never fail with ContainmentError (TOCTOU duplicate name).
        rt = self._new_runtime(
            world_id="w_concurrent_idempotent",
            participant_id="p_agent_race",
            subdir="w_concurrent_idempotent",
            extra_agent_programs={
                "on_clock_step": ProgramSpec(
                    name="on_clock_step",
                    mode="script",
                    source=(
                        "if not ctx.read_data('driver_ready', False):\n"
                        "    ctx.register_wait('app_external', 'run_step', event_type='driver')\n"
                        "    ctx.write_data('driver_ready', True)\n"
                        "result = True\n"
                    ),
                ),
                "run_step": ProgramSpec(
                    name="run_step",
                    mode="script",
                    source=(
                        "p = args.get('payload', {})\n"
                        "result = ctx.call(p['path'], p['program'], p.get('args', {}))\n"
                    ),
                ),
            },
        )
        rt.advance_clock(1.0, raise_on_error=True)

        def agent_call(path: str, program: str, call_args: dict[str, Any] | None = None):
            res = rt.world.dispatch_event(
                "app_external",
                {"type": "driver", "path": path, "program": program, "args": call_args or {}},
                raise_on_error=True,
            )
            for rec in res.records:
                if rec.target_path == "/Agent" and rec.program_name == "run_step":
                    return rec
            raise AssertionError("No run_step execution record found")

        # 1. Live HTTP + SSE write-vs-SSE race on /App/朋友圈 and /App/任务 (emits SSE back to publisher).
        for idx in range(10):
            rec_m = agent_call("/App/朋友圈", "发一条", {"text": f"race moment {idx}"})
            self.assertEqual(rec_m.status, "ok")
            rec_t = agent_call(
                "/App/任务",
                "创建任务",
                {"title": f"race task {idx}", "target_ref": {"capability": "browser"}},
            )
            self.assertEqual(rec_t.status, "ok")

        # Give SSE worker time to finish processing all emitted events.
        time.sleep(0.25)

        # 2. Deterministic Barrier-synchronized concurrent duplicate external events across all 7 stateful capabilities.
        race_envelopes = [
            (
                "/App/聊天/p_race_peer/msg_race_1",
                {
                    "capability": "talk",
                    "type": "talk.message.created",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "thread", "id": "dm_race"},
                    "payload": {"id": "msg_race_1", "thread_id": "dm_race", "thread_type": "dm", "text": "hi"},
                },
            ),
            (
                "/App/群聊/grp_race_1/gmsg_race_1",
                {
                    "capability": "group",
                    "type": "talk.message.created",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "thread", "id": "grp_race_1"},
                    "payload": {"id": "gmsg_race_1", "group_id": "grp_race_1", "thread_type": "group", "text": "grp hi"},
                },
            ),
            (
                "/App/朋友圈/mom_race_dup",
                {
                    "capability": "moments",
                    "type": "moments.post.created",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "moment", "id": "mom_race_dup"},
                    "payload": {"id": "mom_race_dup", "author_id": "p_race_peer", "text": "dup moment"},
                },
            ),
            (
                "/App/日历/cal_race_dup",
                {
                    "capability": "calendar",
                    "type": "calendar.event.created",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "calendar", "id": "cal_race_dup"},
                    "payload": {"id": "cal_race_dup", "title": "dup cal"},
                },
            ),
            (
                "/App/浏览器/page_race_dup",
                {
                    "capability": "browser",
                    "type": "browser.page.opened",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "browser", "id": "page_race_dup"},
                    "payload": {"id": "page_race_dup", "url": "https://example.test/dup"},
                },
            ),
            (
                "/App/展示/art_race_dup",
                {
                    "capability": "showcase",
                    "type": "showcase.item.published",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "showcase", "id": "art_race_dup"},
                    "payload": {"id": "art_race_dup", "title": "dup art"},
                },
            ),
            (
                "/App/任务/task_race_dup",
                {
                    "capability": "tasks",
                    "type": "tasks.task.created",
                    "actor_id": "p_race_peer",
                    "target": {"kind": "task", "id": "task_race_dup"},
                    "payload": {"id": "task_race_dup", "title": "dup task", "target_ref": {"capability": "browser"}},
                },
            ),
        ]

        for expected_path, envelope in race_envelopes:
            barrier = threading.Barrier(4, timeout=5.0)
            race_errors: list[BaseException] = []

            def _worker() -> None:
                try:
                    barrier.wait()
                    rt.world.dispatch_event("app_external", envelope, raise_on_error=True)
                except BaseException as exc:
                    race_errors.append(exc)

            workers = [threading.Thread(target=_worker) for _ in range(4)]
            for w in workers:
                w.start()
            for w in workers:
                w.join(timeout=6.0)

            self.assertEqual(race_errors, [], f"Concurrent sync race failed for {expected_path}: {race_errors}")
            self.assertTrue(_path_exists(rt, expected_path), f"Expected object missing after race: {expected_path}")

        # Verify zero failed execution records (no ContainmentError anywhere in the world log).
        failed_recs = [r for r in rt.world.execution_records() if r.status != "ok"]
        self.assertEqual(failed_recs, [], f"Unexpected failed execution records: {failed_recs}")


def _path_exists(rt: AgentWorldRuntime, path: str) -> bool:
    try:
        return rt.world.resolve_path(path) is not None
    except PathError:
        return False


if __name__ == "__main__":
    unittest.main()
