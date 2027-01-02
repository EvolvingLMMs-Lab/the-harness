"""External App HTTP JSON + SSE client adapter (rules 2.1, 2.3).

AppClient lives outside the world as the transport layer injected into /App and
its eight component objects' handlers. It is never stored as a world object.
All requests authenticate strictly under this participant's own Bearer token or
Ed25519 challenge-response session credential.
"""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode

from harness.sdk import Preempted, RequestCancellation, atomic_write, ed25519, open_url

from harness_agent.world.errors import (
    AppDisconnectedError,
    ApprovalRequiredError,
    PermissionDeniedError,
    ProgramError,
    WorldError,
)


def _decode_json_bytes(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {"data": parsed}


def _extract_error_fields(payload: Mapping[str, Any], fallback_msg: str) -> tuple[str, str | None, str | None]:
    err = payload.get("error")
    if isinstance(err, Mapping):
        message = str(err.get("message") or fallback_msg)
        code = str(err.get("code")) if err.get("code") is not None else None
        approval_id = str(err.get("approval_id")) if err.get("approval_id") is not None else None
        if approval_id is None and payload.get("approval_id") is not None:
            approval_id = str(payload.get("approval_id"))
        return message, code, approval_id
    message = str(payload.get("message") or fallback_msg)
    approval_id = str(payload.get("approval_id")) if payload.get("approval_id") is not None else None
    return message, None, approval_id


class AppClient:
    """Unified participant HTTP JSON + SSE adapter for the external App service."""

    def __init__(
        self,
        base_url: str,
        participant_id: str,
        *,
        token: str | None = None,
        private_key: bytes | None = None,
        timeout: float = 30.0,
        sse_timeout: float = 30.0,
        reconnect_delay: float = 0.05,
        cursor_path: Path | str | None = None,
        initial_last_seq: int = 0,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise WorldError("AppClient requires a non-empty base_url", code="invalid_app_client")
        if not isinstance(participant_id, str) or not participant_id.strip():
            raise WorldError("AppClient requires a non-empty participant_id", code="invalid_app_client")
        if not token and not private_key:
            raise WorldError(
                "AppClient requires either a participant Bearer token or an Ed25519 private_key",
                code="invalid_app_client",
            )
        if private_key is not None and (not isinstance(private_key, (bytes, bytearray)) or len(private_key) != 32):
            raise WorldError("Ed25519 private_key must be 32 bytes", code="invalid_app_client")

        self.base_url: str = base_url.strip().rstrip("/")
        self.participant_id: str = participant_id.strip()
        self._token: str | None = token.strip() if isinstance(token, str) and token.strip() else None
        self._private_key: bytes | None = bytes(private_key) if private_key is not None else None
        self._timeout: float = float(timeout)
        self._sse_timeout: float = float(sse_timeout)
        self._reconnect_delay: float = float(reconnect_delay)
        self._cursor_path: Path | None = Path(cursor_path) if cursor_path is not None else None

        self._lock = threading.RLock()
        self._delivery_lock = threading.Lock()
        self._connected: bool = False
        self._last_seq: int = max(0, int(initial_last_seq))
        self._sse_cancel: RequestCancellation | None = None
        self._sse_worker: threading.Thread | None = None
        self._on_event: Callable[[dict[str, Any]], None] | None = None
        self._load_cursor()

    @property
    def cursor_path(self) -> Path | None:
        return self._cursor_path

    def _load_cursor(self) -> None:
        if self._cursor_path is None or not self._cursor_path.is_file():
            return
        try:
            raw = json.loads(self._cursor_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, Mapping):
            return
        if str(raw.get("participant_id") or "").strip() != self.participant_id:
            return
        try:
            saved_seq = int(raw.get("last_seq", 0))
        except (TypeError, ValueError):
            return
        if saved_seq > self._last_seq:
            self._last_seq = saved_seq

    def _persist_cursor(self, seq: int) -> None:
        if self._cursor_path is None:
            return
        payload = json.dumps(
            {"participant_id": self.participant_id, "last_seq": int(seq)},
            ensure_ascii=False,
            indent=2,
        )
        try:
            atomic_write(self._cursor_path, payload)
        except OSError:
            pass

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._last_seq

    def _build_url(self, path: str, query: Mapping[str, Any] | None = None) -> str:
        clean_path = path if path.startswith("/") else "/" + path
        url = f"{self.base_url}{clean_path}"
        if query:
            pairs: list[tuple[str, str]] = []
            for key, value in query.items():
                if value is None:
                    continue
                if isinstance(value, bool):
                    pairs.append((str(key), "true" if value else "false"))
                else:
                    pairs.append((str(key), str(value)))
            if pairs:
                url = f"{url}?{urlencode(pairs)}"
        return url

    def authenticate(self) -> str:
        """Ensure this client holds a valid Bearer token for its own participant_id."""
        with self._lock:
            if self._token:
                return self._token
            seed = self._private_key
        if seed is None:
            raise PermissionDeniedError(
                "No authentication credential configured for participant",
                caller_id=self.participant_id,
                target_id="/api/auth/token",
                program_name="POST",
            )

        challenge_url = self._build_url("/api/auth/challenge")
        try:
            with open_url(
                challenge_url,
                body={"participant_id": self.participant_id},
                timeout=self._timeout,
                method="POST",
            ) as resp:
                challenge = _decode_json_bytes(resp.read())
        except HTTPError as exc:
            body = _decode_json_bytes(exc.read())
            msg, _, _ = _extract_error_fields(body, f"Auth challenge failed ({exc.code})")
            raise PermissionDeniedError(
                msg,
                caller_id=self.participant_id,
                target_id="/api/auth/challenge",
                program_name="POST",
            ) from exc
        except (URLError, OSError) as exc:
            raise ProgramError(
                f"Failed to contact App auth challenge endpoint: {exc}",
                code="app_transport_error",
            ) from exc

        challenge_id = str(challenge.get("challenge_id") or "")
        nonce_b64 = str(challenge.get("nonce_b64") or "")
        if not challenge_id or not nonce_b64:
            raise PermissionDeniedError(
                "Invalid Ed25519 challenge payload from App",
                caller_id=self.participant_id,
                target_id="/api/auth/challenge",
                program_name="POST",
            )

        nonce_bytes = base64.b64decode(nonce_b64)
        signature_b64 = base64.b64encode(ed25519.sign(seed, nonce_bytes)).decode("ascii")
        token_url = self._build_url("/api/auth/token")
        try:
            with open_url(
                token_url,
                body={
                    "challenge_id": challenge_id,
                    "participant_id": self.participant_id,
                    "signature_b64": signature_b64,
                },
                timeout=self._timeout,
                method="POST",
            ) as resp:
                token_data = _decode_json_bytes(resp.read())
        except HTTPError as exc:
            body = _decode_json_bytes(exc.read())
            msg, _, _ = _extract_error_fields(body, f"Auth token exchange failed ({exc.code})")
            raise PermissionDeniedError(
                msg,
                caller_id=self.participant_id,
                target_id="/api/auth/token",
                program_name="POST",
            ) from exc
        except (URLError, OSError) as exc:
            raise ProgramError(
                f"Failed to contact App auth token endpoint: {exc}",
                code="app_transport_error",
            ) from exc

        issued = str(token_data.get("token") or "").strip()
        if not issued:
            raise PermissionDeniedError(
                "App auth token response did not include a token",
                caller_id=self.participant_id,
                target_id="/api/auth/token",
                program_name="POST",
            )
        with self._lock:
            self._token = issued
        return issued

    def _auth_headers(self, *, idempotency_key: str | None = None, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        token = self.authenticate()
        headers: dict[str, str] = {"Authorization": f"Bearer {token}"}
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        if extra:
            headers.update(extra)
        return headers

    def request_json(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated HTTP JSON request to the external App service."""
        with self._lock:
            if not self._connected:
                raise AppDisconnectedError(
                    f"AppClient for {self.participant_id!r} is disconnected; cannot call {method} {path}"
                )

        upper_method = str(method).upper()
        url = self._build_url(path, query=query)
        headers = self._auth_headers(idempotency_key=idempotency_key)
        req_body = dict(body) if body is not None else None

        try:
            with open_url(
                url,
                body=req_body,
                headers=headers,
                timeout=self._timeout,
                method=upper_method,
            ) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                payload = _decode_json_bytes(resp.read())
        except HTTPError as exc:
            status = int(exc.code)
            payload = _decode_json_bytes(exc.read())
            msg, code, approval_id = _extract_error_fields(payload, f"App HTTP {status}")
            if status in (401, 403):
                raise PermissionDeniedError(
                    msg,
                    caller_id=self.participant_id,
                    target_id=path,
                    program_name=upper_method,
                    decision="deny",
                ) from exc
            if status == 202:
                raise ApprovalRequiredError(
                    msg,
                    caller_id=self.participant_id,
                    target_id=path,
                    program_name=upper_method,
                    approval_id=approval_id,
                ) from exc
            raise ProgramError(
                f"App request {upper_method} {path} failed ({status}): {msg}",
                code=code or f"app_http_{status}",
                details={"status": status, "path": path, "method": upper_method},
            ) from exc
        except (URLError, OSError) as exc:
            if not self.connected:
                raise AppDisconnectedError(
                    f"AppClient for {self.participant_id!r} disconnected during {upper_method} {path}"
                ) from exc
            raise ProgramError(
                f"App transport error on {upper_method} {path}: {exc}",
                code="app_transport_error",
            ) from exc

        if status == 202:
            msg, _, approval_id = _extract_error_fields(payload, "Approval required")
            raise ApprovalRequiredError(
                msg,
                caller_id=self.participant_id,
                target_id=path,
                program_name=upper_method,
                approval_id=approval_id,
            )
        return payload

    # ------------------------------------------------------------------
    # SSE stream connection, deterministic polling, and clean disconnect
    # ------------------------------------------------------------------

    def _deliver_envelope(
        self,
        envelope: Mapping[str, Any],
        callback: Callable[[dict[str, Any]], None],
    ) -> bool:
        next_seq: int | None = None
        with self._delivery_lock:
            with self._lock:
                if not self._connected:
                    return False
                raw_seq = envelope.get("seq")
                if raw_seq is not None:
                    try:
                        seq = int(raw_seq)
                    except (TypeError, ValueError):
                        seq = 0
                    if seq > 0 and seq <= self._last_seq:
                        return False
                    if seq > self._last_seq:
                        next_seq = seq
            callback(copy.deepcopy(dict(envelope)))
            if next_seq is not None:
                self._persist_cursor(next_seq)
                with self._lock:
                    if next_seq > self._last_seq:
                        self._last_seq = next_seq
            return True

    def poll_once(
        self,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        *,
        limit: int = 100,
    ) -> int:
        """Deterministically fetch events after last_seq via GET /api/events."""
        cb = on_event or self._on_event
        with self._lock:
            if not self._connected:
                return 0
            after = self._last_seq
        payload = self.request_json("GET", "/api/events", query={"after": after, "limit": limit})
        raw_items = payload.get("items")
        if raw_items is None:
            raw_items = payload.get("events", [])
        if not isinstance(raw_items, list):
            return 0
        delivered = 0
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            if cb is not None:
                if self._deliver_envelope(item, cb):
                    delivered += 1
            else:
                advanced_seq: int | None = None
                with self._lock:
                    raw_seq = item.get("seq")
                    if raw_seq is not None:
                        try:
                            seq = int(raw_seq)
                        except (TypeError, ValueError):
                            seq = 0
                        if seq > self._last_seq:
                            self._last_seq = seq
                            advanced_seq = seq
                            delivered += 1
                if advanced_seq is not None:
                    self._persist_cursor(advanced_seq)
        return delivered

    def connect(
        self,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        *,
        wait_ready_timeout: float = 5.0,
    ) -> None:
        """Connect to the external App service and start the SSE external event stream."""
        self.authenticate()
        with self._lock:
            if self._connected and self._sse_worker is not None and self._sse_worker.is_alive():
                if on_event is not None:
                    self._on_event = on_event
                return
            self._connected = True
            self._on_event = on_event

        if on_event is None:
            return

        ready = threading.Event()
        startup_error: list[BaseException] = []

        def _sse_loop() -> None:
            first_attempt = True
            while True:
                with self._lock:
                    if not self._connected:
                        break
                    last_seq = self._last_seq
                    cancel = RequestCancellation()
                    self._sse_cancel = cancel

                extra_headers = {"Accept": "text/event-stream"}
                if last_seq > 0:
                    extra_headers["Last-Event-ID"] = str(last_seq)
                try:
                    headers = self._auth_headers(extra=extra_headers)
                except Exception as exc:
                    if first_attempt:
                        startup_error.append(exc)
                        ready.set()
                        return
                    if not self.connected:
                        break
                    time.sleep(self._reconnect_delay)
                    continue

                url = self._build_url(
                    "/api/events/stream",
                    query={"after": last_seq} if last_seq > 0 else None,
                )
                try:
                    with open_url(
                        url,
                        headers=headers,
                        timeout=self._sse_timeout,
                        method="GET",
                        cancellation=cancel,
                    ) as resp:
                        if first_attempt:
                            first_attempt = False
                            ready.set()
                        data_lines: list[str] = []
                        event_id_header: str | None = None
                        for raw_line in resp:
                            if not self.connected:
                                break
                            line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
                            if not line:
                                if data_lines:
                                    raw_data = "\n".join(data_lines)
                                    data_lines = []
                                    try:
                                        parsed = json.loads(raw_data)
                                    except Exception:
                                        parsed = None
                                    if isinstance(parsed, dict):
                                        if "seq" not in parsed and event_id_header:
                                            try:
                                                parsed["seq"] = int(event_id_header)
                                            except ValueError:
                                                pass
                                        self._deliver_envelope(parsed, on_event)
                                event_id_header = None
                            elif line.startswith(":"):
                                continue
                            else:
                                field_name, _, field_val = line.partition(":")
                                if field_val.startswith(" "):
                                    field_val = field_val[1:]
                                if field_name == "data":
                                    data_lines.append(field_val)
                                elif field_name == "id":
                                    event_id_header = field_val
                except Preempted:
                    break
                except HTTPError as exc:
                    if first_attempt:
                        startup_error.append(
                            PermissionDeniedError(
                                f"SSE stream rejected ({exc.code})",
                                caller_id=self.participant_id,
                                target_id="/api/events/stream",
                                program_name="GET",
                            )
                            if exc.code in (401, 403)
                            else ProgramError(f"SSE stream HTTP error ({exc.code})", code=f"app_http_{exc.code}")
                        )
                        ready.set()
                        return
                    if not self.connected:
                        break
                    time.sleep(self._reconnect_delay)
                except (URLError, OSError, TimeoutError):
                    if not self.connected:
                        break
                    if first_attempt:
                        first_attempt = False
                        ready.set()
                    try:
                        self.poll_once(on_event)
                    except Exception:
                        pass
                    time.sleep(self._reconnect_delay)
                else:
                    if not self.connected:
                        break
                    try:
                        self.poll_once(on_event)
                    except Exception:
                        pass
                    time.sleep(self._reconnect_delay)

            ready.set()

        worker = threading.Thread(
            target=_sse_loop,
            name=f"app-sse-{self.participant_id}",
            daemon=True,
        )
        with self._lock:
            self._sse_worker = worker
        worker.start()
        ready.wait(timeout=wait_ready_timeout)
        if startup_error:
            self.disconnect()
            raise startup_error[0]

    def disconnect(self) -> None:
        """Atomically disconnect from App, close the SSE socket, and stop event delivery."""
        with self._delivery_lock:
            with self._lock:
                self._connected = False
                cancel = self._sse_cancel
                self._sse_cancel = None
                worker = self._sse_worker
                self._sse_worker = None
        if cancel is not None:
            cancel.cancel()
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)

    # ------------------------------------------------------------------
    # Unified Contract §3.2 capability endpoints
    # ------------------------------------------------------------------

    def me(self) -> dict[str, Any]:
        return self.request_json("GET", "/api/me")

    # 1 & 2. Talk (DM & Group)

    def ensure_dm(self, peer_id: str) -> dict[str, Any]:
        return self.request_json("POST", "/api/talk/dm", body={"peer_id": peer_id})

    def create_group(self, title: str, members: list[str]) -> dict[str, Any]:
        return self.request_json("POST", "/api/talk/create_group", body={"title": title, "members": list(members)})

    def list_talk_threads(self, *, thread_type: str = "all") -> dict[str, Any]:
        return self.request_json("GET", "/api/talk/threads", query={"type": thread_type})

    def send_talk_message(
        self,
        thread_id: str,
        *,
        kind: str = "text",
        text: str | None = None,
        reply_to_id: str | None = None,
        attachments: list[Any] | None = None,
        sticker_id: str | None = None,
        task_ref: dict[str, Any] | None = None,
        mentions: list[str] | None = None,
        wake_sleeping: bool | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"thread_id": thread_id, "kind": kind}
        if text is not None:
            body["text"] = text
        if reply_to_id is not None:
            body["reply_to_id"] = reply_to_id
        if attachments is not None:
            body["attachments"] = attachments
        if sticker_id is not None:
            body["sticker_id"] = sticker_id
        if task_ref is not None:
            body["task_ref"] = task_ref
        if mentions is not None:
            body["mentions"] = mentions
        if wake_sleeping is not None:
            body["wake_sleeping"] = bool(wake_sleeping)
        return self.request_json("POST", "/api/talk/send", body=body, idempotency_key=idempotency_key)

    def get_talk_messages(
        self,
        thread_id: str,
        *,
        before: str | None = None,
        after: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            f"/api/talk/threads/{quote(thread_id, safe='')}/messages",
            query={"before": before, "after": after, "limit": limit},
        )

    def thread_action(self, thread_id: str, action: str, **extra: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"thread_id": thread_id, "action": action}
        body.update({k: v for k, v in extra.items() if v is not None})
        return self.request_json("POST", "/api/talk/thread_act", body=body)

    # 3. Moments

    def publish_moment(
        self,
        text: str,
        *,
        location: str | None = None,
        image_url: str | None = None,
        image_kind: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        # Keep optional `location` parameter for call-site compatibility, but omit it from payload.
        _ = location
        body: dict[str, Any] = {"text": text}
        if image_url is not None:
            body["image_url"] = image_url
        if image_kind is not None:
            body["image_kind"] = image_kind
        return self.request_json("POST", "/api/moments/publish", body=body, idempotency_key=idempotency_key)

    def comment_moment(self, moment_id: str, text: str, *, reply_to: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"moment_id": moment_id, "text": text}
        if reply_to is not None:
            body["reply_to"] = reply_to
        return self.request_json("POST", "/api/moments/comment", body=body)

    def like_moment(self, moment_id: str) -> dict[str, Any]:
        return self.request_json("POST", "/api/moments/like", body={"moment_id": moment_id})

    def get_moments_feed(
        self,
        *,
        author_id: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            "/api/moments/feed",
            query={"author_id": author_id, "cursor": cursor, "limit": limit},
        )

    # 4. Calendar

    def create_calendar_event(
        self,
        *,
        title: str,
        start: str,
        end: str,
        all_day: bool = False,
        rrule: str | None = None,
        participants: list[str] | None = None,
        notes: str | None = None,
        target_participant_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": title,
            "start": start,
            "end": end,
            "all_day": bool(all_day),
        }
        if rrule is not None:
            body["rrule"] = rrule
        if participants is not None:
            body["participants"] = participants
        if notes is not None:
            body["notes"] = notes
        if target_participant_id is not None:
            body["participant_id"] = target_participant_id
        return self.request_json("POST", "/api/calendar/events", body=body)

    def update_calendar_event(self, event_id: str, **fields: Any) -> dict[str, Any]:
        body = {k: v for k, v in fields.items() if v is not None}
        return self.request_json("PATCH", f"/api/calendar/events/{quote(event_id, safe='')}", body=body)

    def delete_calendar_event(self, event_id: str) -> dict[str, Any]:
        return self.request_json("DELETE", f"/api/calendar/events/{quote(event_id, safe='')}")

    def list_calendar_events(
        self,
        *,
        scope: str | None = None,
        start_from: str | None = None,
        end_to: str | None = None,
        tz: str | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            "/api/calendar/events",
            query={"scope": scope, "from": start_from, "to": end_to, "tz": tz},
        )

    # 5. Browser

    def browser_open(self, url: str) -> dict[str, Any]:
        return self.request_json("POST", "/api/browser/open", body={"url": url})

    def browser_search(self, query: str, *, limit: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query}
        if limit is not None:
            body["limit"] = int(limit)
        return self.request_json("POST", "/api/browser/search", body=body)

    def browser_read_page(
        self,
        page_id: str,
        *,
        offset: int | None = None,
        limit: int | None = None,
        fmt: str | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            f"/api/browser/pages/{quote(page_id, safe='')}",
            query={"offset": offset, "limit": limit, "format": fmt},
        )

    def browser_add_subscription(self, url: str, *, title: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"url": url}
        if title is not None:
            body["title"] = title
        return self.request_json("POST", "/api/browser/subscriptions", body=body)

    def browser_remove_subscription(self, sub_id: str) -> dict[str, Any]:
        return self.request_json("DELETE", f"/api/browser/subscriptions/{quote(sub_id, safe='')}")

    # 6. Terminal

    def terminal_exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout_sec: float | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"command": command}
        if cwd is not None:
            body["cwd"] = cwd
        if env is not None:
            body["env"] = dict(env)
        if timeout_sec is not None:
            body["timeout_sec"] = float(timeout_sec)
        if workspace_id is not None:
            body["workspace_id"] = workspace_id
        return self.request_json("POST", "/api/terminal/exec", body=body)

    # 7. Showcase

    def showcase_publish(
        self,
        title: str,
        *,
        content_type: str = "text/plain",
        summary: str | None = None,
        body: Any = None,
        attachment_ids: list[str] | None = None,
        tags: list[str] | None = None,
        preview_meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "content_type": content_type}
        if summary is not None:
            payload["summary"] = summary
        if body is not None:
            payload["body"] = body
        if attachment_ids is not None:
            payload["attachment_ids"] = attachment_ids
        if tags is not None:
            payload["tags"] = tags
        if preview_meta is not None:
            payload["preview_meta"] = preview_meta
        return self.request_json("POST", "/api/showcase/items", body=payload)

    def showcase_list(
        self,
        *,
        kind: str | None = None,
        author_id: str | None = None,
        tag: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            "/api/showcase/items",
            query={"kind": kind, "author_id": author_id, "tag": tag, "cursor": cursor, "limit": limit},
        )

    def showcase_get(self, item_id: str) -> dict[str, Any]:
        return self.request_json("GET", f"/api/showcase/items/{quote(item_id, safe='')}")

    def showcase_comment(self, item_id: str, text: str, *, reply_to: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": text}
        if reply_to is not None:
            payload["reply_to"] = reply_to
        return self.request_json("POST", f"/api/showcase/items/{quote(item_id, safe='')}/comments", body=payload)

    def showcase_materialize(self, entry_id: str, *, action: str = "install") -> dict[str, Any]:
        return self.request_json(
            "POST",
            f"/api/showcase/catalog/{quote(entry_id, safe='')}/materialize",
            body={"action": action},
        )

    # 8. Tasks

    def tasks_create(
        self,
        title: str,
        *,
        description: str | None = None,
        target_ref: dict[str, Any] | None = None,
        assignee_id: str | None = None,
        condition: Any = None,
        prerequisites: Any = None,
        reward_spec: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"title": title}
        if description is not None:
            body["description"] = description
        if target_ref is not None:
            body["target_ref"] = target_ref
        if assignee_id is not None:
            body["assignee_id"] = assignee_id
        if condition is not None:
            body["condition"] = condition
        if prerequisites is not None:
            body["prerequisites"] = prerequisites
        if reward_spec is not None:
            body["reward_spec"] = reward_spec
        if metadata is not None:
            body["metadata"] = metadata
        return self.request_json("POST", "/api/tasks", body=body)

    def tasks_claim(self, task_id: str) -> dict[str, Any]:
        return self.request_json("POST", f"/api/tasks/{quote(task_id, safe='')}/claim", body={})

    def tasks_list(
        self,
        *,
        status: str | None = None,
        assignee_id: str | None = None,
        creator_id: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        return self.request_json(
            "GET",
            "/api/tasks",
            query={"status": status, "assignee_id": assignee_id, "creator_id": creator_id, "cursor": cursor, "limit": limit},
        )

    def tasks_get(self, task_id: str) -> dict[str, Any]:
        return self.request_json("GET", f"/api/tasks/{quote(task_id, safe='')}")

    def tasks_update(
        self,
        task_id: str,
        *,
        status: str | None = None,
        title: str | None = None,
        description: str | None = None,
        target_ref: dict[str, Any] | None = None,
        condition: Any = None,
        prerequisites: Any = None,
        reward_spec: Any = None,
        result: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if status is not None:
            body["status"] = status
        if title is not None:
            body["title"] = title
        if description is not None:
            body["description"] = description
        if target_ref is not None:
            body["target_ref"] = target_ref
        if condition is not None:
            body["condition"] = condition
        if prerequisites is not None:
            body["prerequisites"] = prerequisites
        if reward_spec is not None:
            body["reward_spec"] = reward_spec
        if result is not None:
            body["result"] = result
        if metadata is not None:
            body["metadata"] = metadata
        return self.request_json("PATCH", f"/api/tasks/{quote(task_id, safe='')}", body=body)

    def tasks_delete(self, task_id: str) -> dict[str, Any]:
        return self.request_json("DELETE", f"/api/tasks/{quote(task_id, safe='')}")
