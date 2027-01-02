"""Approval requests must reach the owner, and only the owner answers them.

Each request carries an opaque machine ID (`apr_<hex>`) shared across the host, desktop
app, and TUI. A human-typable short code (e.g. `A7`) is allocated ONLY on demand by the
external plain-text channel adapter (`_to_channel`) when notifying a bound text-only chat
channel (where "A7 approve" / "A7 reject" is parsed directly by `parse()`, never by the
model). The first answer wins; later ones see "handled elsewhere". A request left
unanswered for approvals.timeout_minutes (30) ends as cancelled, never as done.

System notifications are only for what the owner must decide or know: approval requests,
the spending limit reached, an action that failed or ended unknown, an expired channel
login. Everything else is only marked in the list; general.notifications switches them."""
import re
import secrets
import threading
import time

from harness_agent.places.chats import MAIN, outcome_fields
from harness_agent.memory.experience import scrub_secrets
from harness_agent.memory.state import read, save

NOTIFY = ("approval", "limit", "failed", "login")
KEEP = 200
CODE = re.compile(r"^\s*([A-Za-z]\d{1,3})\s+(approve|approved|yes|ok|reject|rejected|no|同意|批准|拒绝|不同意)\b",
                  re.I)
ACCEPT = ("approve", "approved", "yes", "ok", "同意", "批准")
_UNSAFE_BOARD_LABEL_RE = re.compile(r"[/\\=?@`'\"]|--|://|:\s*[A-Za-z]:")
_SAFE_VERB_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]{0,47}$")
_GENERIC_BOARD_VERBS = frozenset({"", "other", "tool", "action", "task step", "acp tool", "mcp"})


def _sanitize_approval_board_label(structured_title, canonical_verb: str, eff: str, effect_label=None) -> str:
    """Return a strictly sanitized category/verb label for TaskBoard mirroring.

    L4 Hard Invariant: NEVER leak raw file paths, URLs, tokens, secrets, or command arguments
    into shared-visible `TaskBoard.last_progress`."""
    candidates: list[str] = []
    if isinstance(structured_title, dict):
        en = " ".join(str(structured_title.get("en") or "").split()).strip()
        if en:
            candidates.append(en)
    verb = " ".join(str(canonical_verb or "").split()).strip()
    if verb and verb.lower() not in _GENERIC_BOARD_VERBS and _SAFE_VERB_RE.fullmatch(verb):
        candidates.append(verb)
    if isinstance(effect_label, dict):
        eff_en = " ".join(str(effect_label.get("en") or "").split()).strip()
        if eff_en:
            candidates.append(eff_en)
    clean_eff = " ".join(str(eff or "").split()).strip()
    if clean_eff and _SAFE_VERB_RE.fullmatch(clean_eff):
        candidates.append(clean_eff)
    for cand in candidates:
        if len(cand) > 64:
            continue
        if _UNSAFE_BOARD_LABEL_RE.search(cand):
            continue
        if scrub_secrets(cand) != cand:
            continue
        return cand
    return "action"


def _clean_channel_field(value: str, limit: int) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    text = scrub_secrets(text)
    if len(text) > limit:
        return text[: max(1, limit - 1)].rstrip() + "…"
    return text


_AUTHORITY_LABELS = {
    "own": "autonomous",
}
_HIGH_RISK_CARD_EFFECTS = frozenset({"delete", "pay", "credentials", "irreversible"})


def _approval_channel_parts(
    ch_code: str,
    row: dict,
    *,
    summary: str = "",
    identity_name: str = "",
    chat_title: str = "",
    place_label: str = "",
    recent_context: str = "",
) -> dict:
    """Extract normalized, secret-scrubbed fields shared by plain-text and card channel formatters."""
    title_obj = row.get("title")
    raw_title = (
        title_obj.get("en") or title_obj.get("zh")
        if isinstance(title_obj, dict)
        else title_obj
    )
    headline = _clean_channel_field(raw_title or summary or row.get("what") or "Approval required", 140)
    eff_obj = row.get("effect_label")
    raw_eff = (
        eff_obj.get("en") or eff_obj.get("zh")
        if isinstance(eff_obj, dict)
        else (eff_obj or row.get("effect") or "")
    )
    eff_label = _clean_channel_field(raw_eff, 40)
    clean_id = _clean_channel_field(identity_name, 48)
    prefix = f"[{clean_id} · {ch_code}]" if clean_id else f"[{ch_code}]"
    header = f"{prefix} {headline}"
    if eff_label and eff_label.lower() not in headline.lower():
        header = f"{header} ({eff_label})"

    clean_chat = _clean_channel_field(chat_title, 80)
    raw_auth = str(row.get("authority") or "").strip().lower()
    auth_label = _AUTHORITY_LABELS.get(raw_auth, _clean_channel_field(raw_auth, 32))
    chat_line = ""
    if clean_chat and auth_label:
        chat_line = f"{clean_chat} ({auth_label})"
    elif clean_chat:
        chat_line = clean_chat
    elif auth_label:
        chat_line = auth_label

    clean_ctx = _clean_channel_field(recent_context, 160)
    if clean_ctx and clean_ctx.lower() == headline.lower():
        clean_ctx = ""

    detail = row.get("detail") if isinstance(row.get("detail"), dict) else {}
    clean_place = _clean_channel_field(place_label or row.get("place") or "", 80)
    clean_cwd = _clean_channel_field(detail.get("cwd") or "", 140)
    place_line = ""
    if clean_place and clean_cwd and clean_place.lower() != clean_cwd.lower():
        place_line = f"{clean_place} · {clean_cwd}"
    elif clean_place:
        place_line = clean_place
    elif clean_cwd:
        place_line = clean_cwd

    clean_reason = _clean_channel_field(row.get("policy_reason") or "", 160)
    if clean_reason.lower() in ("approve", "approved"):
        clean_reason = ""

    clean_cmd = _clean_channel_field(detail.get("command") or "", 260)
    clean_path = _clean_channel_field(detail.get("path") or "", 200)
    clean_url = _clean_channel_field(detail.get("url") or "", 200)
    clean_target = _clean_channel_field(row.get("target") or "", 200)
    payload_kind, payload_value = "", ""
    if clean_cmd:
        payload_kind, payload_value = "Command", clean_cmd
    elif clean_path:
        payload_kind, payload_value = "Path", clean_path
    elif clean_url:
        payload_kind, payload_value = "URL", clean_url
    elif clean_target and clean_target.lower() != headline.lower():
        payload_kind, payload_value = "Target", clean_target

    effect = str(row.get("effect") or "").strip().lower()
    return {
        "header": header,
        "chat": chat_line,
        "context": clean_ctx,
        "place": place_line,
        "reason": clean_reason,
        "payload_kind": payload_kind,
        "payload_value": payload_value,
        "effect": effect,
        "reply_hint": f'Reply "{ch_code} approve" or "{ch_code} reject".',
    }


def format_channel_approval(
    ch_code: str,
    row: dict,
    *,
    summary: str = "",
    identity_name: str = "",
    chat_title: str = "",
    place_label: str = "",
    recent_context: str = "",
) -> str:
    """Format a deterministic, secret-scrubbed, multi-line approval prompt for external IM channels."""
    parts = _approval_channel_parts(
        ch_code,
        row,
        summary=summary,
        identity_name=identity_name,
        chat_title=chat_title,
        place_label=place_label,
        recent_context=recent_context,
    )
    lines = [parts["header"]]
    if parts["chat"]:
        lines.append(f"Chat: {parts['chat']}")
    if parts["context"]:
        lines.append(f"Context: {parts['context']}")
    if parts["place"]:
        lines.append(f"Place: {parts['place']}")
    if parts["reason"]:
        lines.append(f"Reason: {parts['reason']}")
    if parts["payload_kind"] and parts["payload_value"]:
        lines.append(f"{parts['payload_kind']}: {parts['payload_value']}")
    lines.append(parts["reply_hint"])
    return "\n".join(lines)


def format_channel_approval_card(
    ch_code: str,
    row: dict,
    *,
    summary: str = "",
    identity_name: str = "",
    chat_title: str = "",
    place_label: str = "",
    recent_context: str = "",
) -> dict:
    """Format a deterministic, secret-scrubbed markdown card payload for card-capable IM channels."""
    parts = _approval_channel_parts(
        ch_code,
        row,
        summary=summary,
        identity_name=identity_name,
        chat_title=chat_title,
        place_label=place_label,
        recent_context=recent_context,
    )
    body: list[str] = []
    if parts["chat"]:
        body.append(f"**Chat**: {parts['chat']}")
    if parts["context"]:
        body.append(f"**Context**: {parts['context']}")
    if parts["place"]:
        body.append(f"**Place**: {parts['place']}")
    if parts["reason"]:
        body.append(f"**Reason**: {parts['reason']}")
    if parts["payload_kind"] == "Command" and parts["payload_value"]:
        fence = "````" if "```" in parts["payload_value"] else "```"
        body.append(f"**Command**\n{fence}sh\n{parts['payload_value']}\n{fence}")
    elif parts["payload_kind"] and parts["payload_value"]:
        body.append(f"**{parts['payload_kind']}**: `{parts['payload_value']}`")
    body.append(f"\n> {parts['reply_hint']}")
    template = "red" if parts["effect"] in _HIGH_RISK_CARD_EFFECTS else "orange"
    return {
        "title": parts["header"][:200],
        "markdown": "\n".join(body),
        "template": template,
    }


def _resolve_send_card(place, send_verb: str, messages_decl: dict) -> tuple[str | None, set[str]]:
    """Return `(send_card_verb, supported_arg_keys)` if `place` exposes a markdown card send verb."""
    explicit = messages_decl.get("send_card") if isinstance(messages_decl, dict) else None
    candidate = str(explicit or "").strip()
    if not candidate and "." in str(send_verb or ""):
        candidate = f"{send_verb.rsplit('.', 1)[0]}.send_card"
    if not candidate:
        return None, set()
    vocab_fn = getattr(place, "vocabulary", None)
    if callable(vocab_fn):
        try:
            verbs = (vocab_fn() or {}).get("verbs") or {}
        except Exception:
            verbs = {}
        spec = verbs.get(candidate)
        if not isinstance(spec, dict):
            return None, set()
        props = ((spec.get("params") or {}).get("properties") or {})
        if not isinstance(props, dict) or "markdown" not in props:
            return None, set()
        return candidate, set(props.keys())
    if explicit:
        return candidate, {"markdown", "title", "template"}
    return None, set()


def parse(text):
    """("A7", True | False) for "A7 approve" / "A7 reject" (and 同意 / 拒绝), else None."""
    found = CODE.match(str(text or ""))
    if not found:
        return None
    return found.group(1).upper(), found.group(2).lower() in ACCEPT


class Approvals:
    """One identity's approval requests and notifications (its life's)."""

    def __init__(self, life):
        self.life = life
        self.path = life.identity.directory / "approvals.json"
        saved = read(self.path, {})
        self.rows = saved.get("requests") or []
        self.notes = saved.get("notifications") or []
        self._waits = {}
        raw_session = saved.get("session_allowed") or []
        self._session_allowed = {
            (str(pair[0]), str(pair[1]))
            for pair in raw_session
            if isinstance(pair, (list, tuple))
            and len(pair) == 2
            and str(pair[1]).strip()
            and str(pair[1]).strip().lower() not in ("login", "credentials")
        }
        self._lock = threading.RLock()
        self._next = int(saved.get("next") or 1)
        # Requests still waiting from before a restart cannot be answered by the turn that
        # asked (it ended with the process): they end as cancelled.
        restart_reason = "the host restarted while it waited"
        for row in self.rows:
            if not row.get("id") and row.get("code"):
                row["id"] = str(row["code"])
            if row["state"] == "waiting":
                row.update(state="cancelled", reason=restart_reason, answered=self.life.clock())
                if row.get("id"):
                    self._sync_resolution_to_host(str(row["id"]), "cancelled", restart_reason)
            if (row["state"] == "cancelled" and row.get("reason") == restart_reason
                    and row.get("id") and not row.get("restart_card_synced")):
                for chat in dict.fromkeys((MAIN, row.get("chat") or MAIN)):
                    self.life.chats.cancel_waiting_approval(chat, row["id"], row.get("what") or "", restart_reason)
                row["restart_card_synced"] = True
        self._save()

    def _host_server(self):
        return getattr(self.life, "server", None)

    def _mirror_pending_to_host(self, row: dict, summary: str, dur: float) -> None:
        """Mirror a waiting `Life.approvals` request into `server.approvals` (`auth.sqlite3`)
        and emit `approval.requested` on the unified `EventBus`."""
        server = self._host_server()
        host_store = getattr(server, "approvals", None) if server is not None else None
        if host_store is None:
            return
        identity = getattr(self.life, "identity", None)
        identity_id = str(getattr(identity, "id", "") or "").strip()
        identity_name = str(getattr(identity, "name", "") or identity_id).strip()
        req_id = str(row.get("id") or "").strip()
        if not identity_id or not req_id:
            return
        try:
            auth_store = getattr(server, "auth", None)
            if auth_store is not None and hasattr(auth_store, "ensure_participant"):
                auth_store.ensure_participant(identity_id, display_name=identity_name or identity_id)
            chat = str(row.get("chat") or MAIN)
            place = str(row.get("place") or "").strip()
            obj_kind = "place" if place else "agent"
            obj_id = (place if place else f"{identity_id}:{chat}")[:160]
            action = str(row.get("verb") or row.get("effect") or "action").strip()[:160] or "action"
            ttl_sec = float(dur) if dur and float(dur) > 0 else 86400.0 * 30.0
            payload = {
                "source": "life",
                "identity": identity_id,
                "partner_id": identity_id,
                "chat": chat,
                "what": str(row.get("what") or ""),
                "verb": str(row.get("verb") or ""),
                "effect": str(row.get("effect") or ""),
                **({"place": place} if place else {}),
                **({"target": row["target"]} if row.get("target") else {}),
                **({"title": row["title"]} if row.get("title") else {}),
            }
            created = host_store.create(
                requester_id=identity_id,
                object_kind=obj_kind,
                object_id=obj_id,
                action=action,
                scope_summary=summary or str(row.get("what") or ""),
                request_payload=payload,
                ttl_sec=ttl_sec,
                now=float(row.get("created") or self.life.clock()),
                approval_id=req_id,
            )
            platform = getattr(server, "platform", None)
            events = getattr(platform, "events", None) if platform is not None else None
            if events is not None:
                events.emit(
                    "approval",
                    "approval.requested",
                    identity_id,
                    "approval",
                    req_id,
                    {
                        "approval_id": req_id,
                        "object_kind": obj_kind,
                        "object_id": obj_id,
                        "action": action,
                        "identity": identity_id,
                        "chat": chat,
                        "scope_summary": created.get("scope_summary", ""),
                    },
                    audience={"participants": [identity_id], "perm": "approval.decide"},
                )
        except Exception:
            pass

    def _sync_resolution_to_host(
        self,
        req_id: str,
        state: str,
        reason: str,
        *,
        by: str | None = None,
        scope: str | None = None,
    ) -> None:
        """Resolve the counterpart in `server.approvals` and emit `approval.decided`/`approval.expired`
        when this transition originated outside `POST /api/approvals/{id}/decide`."""
        server = self._host_server()
        host_store = getattr(server, "approvals", None) if server is not None else None
        if host_store is None or not hasattr(host_store, "resolve_external"):
            return
        mapped_status = {
            "approved": "approved",
            "rejected": "denied",
            "cancelled": "expired",
        }.get(str(state or "").strip().lower())
        if mapped_status is None:
            return
        mapped_scope = {
            "once": "once",
            "session": "session",
            "place": "always",
        }.get(str(scope or "").strip().lower()) if scope else None
        try:
            resolved = host_store.resolve_external(
                str(req_id),
                mapped_status,
                decision_by=by,
                decision_reason=str(reason or ""),
                remember_scope=mapped_scope,
                now=self.life.clock(),
            )
            if resolved is None:
                return
            platform = getattr(server, "platform", None)
            events = getattr(platform, "events", None) if platform is not None else None
            if events is not None:
                identity = getattr(self.life, "identity", None)
                identity_id = str(getattr(identity, "id", "") or "").strip()
                event_type = "approval.expired" if mapped_status == "expired" else "approval.decided"
                actor_id = str(by or identity_id or "system")
                participants = [p for p in dict.fromkeys((resolved.get("requester_id"), by)) if p]
                events.emit(
                    "approval",
                    event_type,
                    actor_id,
                    "approval",
                    str(req_id),
                    {
                        "approval_id": str(req_id),
                        "status": resolved.get("status"),
                        "decision": "approve" if mapped_status == "approved" else ("deny" if mapped_status == "denied" else "expired"),
                        "object_kind": resolved.get("object_kind"),
                        "object_id": resolved.get("object_id"),
                        "action": resolved.get("action"),
                        "remember_scope": resolved.get("remember_scope"),
                    },
                    audience={"participants": participants, "perm": "approval.decide"},
                )
        except Exception:
            pass

    def _save(self) -> None:
        with self._lock:
            save(self.path, {
                "requests": self.rows[-KEEP:],
                "notifications": self.notes[-KEEP:],
                "next": self._next,
                "session_allowed": [[chat, key] for chat, key in sorted(self._session_allowed)],
            })

    def timeout(self) -> float:
        from harness.sdk import Settings, data

        try:
            minutes = float(Settings(data()).get().get("approvals", {}).get("timeout_minutes", 0))
            return max(0.0, minutes) * 60.0
        except Exception:
            return 0.0

    def pending(self) -> list:
        return [row for row in self.rows if row["state"] == "waiting"]

    def _new_id(self) -> str:
        used = {str(row.get("id") or "") for row in self.rows}
        while True:
            req_id = f"apr_{secrets.token_hex(6)}"
            if req_id not in used:
                return req_id

    def _channel_code(self) -> str:
        """Allocate a short human-typable code ONLY for plain-text external chat channels."""
        used = {str(row.get("channel_code") or row.get("code") or "") for row in self.pending()}
        while True:
            code = f"A{self._next % 100 or 1}"
            self._next += 1
            if code not in used:
                return code

    def _find_row(self, key: str) -> dict | None:
        raw = str(key or "").strip()
        if not raw:
            return None
        upper = raw.upper()
        for r in reversed(self.rows):
            if str(r.get("id") or "") == raw:
                return r
        for r in reversed(self.rows):
            if str(r.get("channel_code") or "").upper() == upper or str(r.get("code") or "").upper() == upper:
                return r
        return None

    def ask(self, chat, what, *, verb=None, place=None, effect=None, timeout=None, authority=None,
            title=None, target=None, effect_label=None, detail=None, policy_reason=None) -> tuple:
        """Put a structured human-readable request to the owner and wait:
        ("approved" | "rejected" | "cancelled", reason)."""
        from harness.sdk import approval as approval_ssot

        if authority is None:
            levels = getattr(self.life, "levels", None)
            if isinstance(levels, dict):
                authority = levels.get(chat)
        presented = approval_ssot.present({
            "what": what,
            **({"verb": verb} if verb else {}),
            **({"effect": effect} if effect else {}),
            **({"title": title} if title else {}),
            **({"target": target} if target else {}),
            **({"detail": detail} if detail else {}),
        })
        eff = str(effect or presented["effect"])
        canonical_verb = str(presented["verb"] if (not verb or str(verb).strip().lower() in ("other", "tool", "action", "task step")) else verb)
        structured_title = title if isinstance(title, dict) else presented["title"]
        structured_target = target if target is not None else presented["target"]
        structured_effect_label = effect_label if isinstance(effect_label, dict) else presented["effect_label"]
        structured_detail = detail if isinstance(detail, dict) and detail else presented.get("detail")
        clean_what = presented["what"] if (not what or approval_ssot.is_host_bridge_tool(str(what)) or "— {" in str(what)) else str(what)

        clean_policy_reason = " ".join(str(policy_reason or "").split()).strip()[:200]
        # Keep the requesting turn: the worker may already be on its successor by the next poll.
        job = getattr(self.life, "current", {}).get(chat)
        scope_key = (str(chat), str(canonical_verb or eff or ""))
        with self._lock:
            if job is not None and job.stopped:
                return "cancelled", job.stopped
            if scope_key[1] and eff not in ("login", "credentials") and scope_key in self._session_allowed:
                return "approved", "allowed for this session"
            req_id = self._new_id()
            now = self.life.clock()
            dur = float(timeout) if timeout is not None else self.timeout()
            expires = (now + dur) if dur > 0 else None
            row = {
                "id": req_id,
                "chat": chat,
                "what": clean_what,
                "title": structured_title,
                "target": structured_target,
                "verb": canonical_verb,
                "place": place,
                "effect": eff,
                "effect_label": structured_effect_label,
                **({"detail": structured_detail} if structured_detail else {}),
                **({"authority": authority} if authority else {}),
                **({"policy_reason": clean_policy_reason} if clean_policy_reason else {}),
                "created": now,
                "expires": expires,
                "state": "waiting",
            }
            self.rows.append(row)
            # Kept here: an answer may come (and take it from _waits) before the card is out.
            waited = threading.Event()
            self._waits[req_id] = (waited, job)
            self._save()
        sync_cb = getattr(self.life, "_on_approval_board_sync", None)
        if callable(sync_cb):
            try:
                sanitized_label = _sanitize_approval_board_label(
                    structured_title,
                    canonical_verb,
                    eff,
                    structured_effect_label,
                )
                sync_cb(chat=chat, req_id=req_id, state="waiting", label=sanitized_label)
            except Exception:
                pass
        card = {
            "id": req_id,
            "what": clean_what,
            "title": structured_title,
            "target": structured_target,
            "verb": canonical_verb,
            "effect": eff,
            "effect_label": structured_effect_label,
            **({"place": place} if place else {}),
            **({"detail": structured_detail} if structured_detail else {}),
            **({"authority": authority} if authority else {}),
            **({"policy_reason": clean_policy_reason} if clean_policy_reason else {}),
            "state": "waiting",
            "expires": row["expires"],
        }
        self.life.chats.record(MAIN, "approval", **card, **({"in_chat": chat} if chat != MAIN else {}))
        if chat != MAIN:
            self.life.chats.record(chat, "approval", **card)
        summary = f"{structured_title.get('en') or clean_what}" + (
            f": {structured_target}" if structured_target and structured_target.lower() != str(structured_title.get("en") or "").lower() else ""
        )
        self._mirror_pending_to_host(row, summary, dur)
        self.notify("approval", f"{self.life.identity.name} needs approval", summary, chat=chat)
        self._to_channel(row, summary)
        # The tree hears it too: the built-in node reminds the owner (notified=True avoids duplicate notification).
        self.life.tell(None, {"type": "approval.waiting",
                              "data": {"id": req_id, "what": clean_what, "chat": chat, "notified": True},
                              "source": "agent"})
        while not waited.wait(1.0):
            stopped = job.stopped if job is not None else None
            if not stopped and (job is None or self.life.current.get(chat) is job):
                stopped = self.life.stopping(chat)
            expired = row["expires"] is not None and self.life.clock() >= row["expires"]
            if stopped or expired or self.life.closing.is_set():
                self._end(req_id, "cancelled", stopped or ("nobody answered in time" if not self.life.closing.is_set()
                                                            else "the host quit"))
                break
        with self._lock:
            return row["state"], row.get("reason") or ""

    def _grant_place_norm(
        self,
        place_id: str,
        eff: str,
        *,
        chat: str | None = None,
        actor_id: str | None = None,
    ) -> dict | None:
        """Persist an externally approved allow norm for `(place_id, eff)` through the canonical
        `Life.grant_owner_place_norm` helper (or fallback to `norms.json` on stub lifes)."""
        from harness.sdk import authority as safety

        clean_place = str(place_id or "").strip()
        clean_eff = str(eff or "").strip().lower()
        if not clean_place or clean_eff not in safety.APPROVE:
            return None
        helper = getattr(self.life, "grant_owner_place_norm", None)
        if callable(helper):
            return helper(clean_place, clean_eff, chat=chat)
        norms_path = self.life.identity.directory / "norms.json"
        norms = getattr(self.life, "norms", None)
        if not isinstance(norms, list):
            norms = read(norms_path, [])
            if not isinstance(norms, list):
                norms = []
        for existing in norms:
            if (
                isinstance(existing, dict)
                and existing.get("status", "active") == "active"
                and existing.get("place") == clean_place
                and str(existing.get("action") or "deny").lower() == "allow"
                and existing.get("by") == "owner"
                and clean_eff in {str(e).strip().lower() for e in (existing.get("effects") or []) if e}
            ):
                self.life.norms = norms
                return existing
        used_ids = {str(r.get("id") or "") for r in norms if isinstance(r, dict)}
        norm_id = f"n{time.time_ns() % 10**10}"
        while norm_id in used_ids:
            norm_id = f"n{(time.time_ns() + secrets.randbelow(10000) + 1) % 10**10}"
        row = {
            "id": norm_id,
            "place": clean_place,
            "rule": f"Allow {clean_eff} in {clean_place}"[:300],
            "mode": "custom",
            "action": "allow",
            "effects": [clean_eff],
            "by": "owner",
            **({"decided_by": actor_id} if actor_id else {}),
            "status": "active",
            "updated": self.life.clock(),
        }
        norms = [*norms, row][-50:]
        self.life.norms = norms
        save(norms_path, norms)
        return row

    def _request_stopped(self, req_id):
        _, job = self._waits.get(req_id, (None, None))
        return job.stopped if job is not None else None

    def answer(
        self,
        request_id,
        accept,
        reason="",
        by="app",
        scope="once",
        *,
        actor_id: str | None = None,
    ) -> dict:
        """Record an authorized participant's answer (accepting opaque `id`, external `channel_code`,
        or legacy `code`). The first answer wins: {id, state, handled_elsewhere, decided_by}.
        `scope`: "once" (default), "session" (auto-allow the same verb in this chat), or
        "place" (persist a place-scoped allow norm for (place, effect))."""
        from harness.sdk import authority as safety

        decider = str(actor_id or by or "app").strip() or "app"
        raw_scope = str(scope or "once").strip().lower()
        requested_scope = raw_scope if raw_scope in ("once", "session", "place") else "once"
        effective_scope = "once"
        sibling_ids: list[str] = []
        norm_id: str | None = None
        with self._lock:
            row = self._find_row(request_id)
            if row is None:
                raise ValueError(f"no approval request {request_id}")
            req_id = str(row.get("id") or row.get("code") or request_id)
            if row["state"] != "waiting":
                return {"id": req_id, "state": row["state"], "handled_elsewhere": True}
            eff = str(row.get("effect") or "").strip().lower()
            # A late answer can wake the waiter before its next stop poll.
            stopped = self._request_stopped(req_id)
            if not stopped and accept and requested_scope == "session":
                key = str(row.get("verb") or eff or "")
                chat_id = str(row.get("chat") or "")
                if key and eff not in ("login", "credentials"):
                    effective_scope = "session"
                    self._session_allowed.add((chat_id, key))
                    for other in self.rows:
                        other_id = str(other.get("id") or other.get("code") or "")
                        other_eff = str(other.get("effect") or "").strip().lower()
                        if (
                            other.get("state") == "waiting"
                            and other_id
                            and other_id != req_id
                            and str(other.get("chat") or "") == chat_id
                            and str(other.get("verb") or other_eff or "") == key
                            and other_eff not in ("login", "credentials")
                        ):
                            sibling_ids.append(other_id)
            elif not stopped and accept and requested_scope == "place":
                place_id = str(row.get("place") or "").strip()
                if place_id and eff in safety.APPROVE:
                    norm_row = self._grant_place_norm(place_id, eff, chat=row.get("chat"), actor_id=decider)
                    if norm_row is not None:
                        effective_scope = "place"
                        norm_id = str(norm_row.get("id") or "") or None
                        canon_place = str(norm_row.get("place") or place_id).strip()
                        for other in self.rows:
                            other_id = str(other.get("id") or other.get("code") or "")
                            other_eff = str(other.get("effect") or "").strip().lower()
                            other_place = str(other.get("place") or "").strip()
                            if (
                                other.get("state") == "waiting"
                                and other_id
                                and other_id != req_id
                                and other_eff == eff
                                and other_place in (place_id, canon_place)
                            ):
                                sibling_ids.append(other_id)
        if stopped:
            self._end(req_id, "cancelled", stopped)
            return {"id": req_id, "state": row["state"], "handled_elsewhere": True}
        if accept:
            if effective_scope == "place":
                default_reason = "allowed for this place"
            elif effective_scope == "session":
                default_reason = "allowed for this session"
            else:
                default_reason = "approved"
        else:
            default_reason = "rejected"
        self._end(
            req_id,
            "approved" if accept else "rejected",
            reason or default_reason,
            by=decider,
            scope=effective_scope,
        )
        for other_id in sibling_ids:
            self._end(other_id, "approved", reason or default_reason, by=decider, scope=effective_scope)
        result = {
            "id": req_id,
            "state": row["state"],
            "handled_elsewhere": False,
            "scope": effective_scope,
            "decided_by": decider,
        }
        if norm_id:
            result["norm_id"] = norm_id
        return result

    def _end(self, req_id, state, reason, by=None, *, scope: str | None = None) -> None:
        with self._lock:
            row = self._find_row(req_id)
            if row is None or row["state"] != "waiting":
                return
            canonical_id = str(row.get("id") or row.get("code") or req_id)
            # A session or place grant can also resolve sibling requests.
            stopped = self._request_stopped(canonical_id)
            if stopped:
                state, reason, by, scope = "cancelled", stopped, None, None
            row.update(state=state, reason=reason, answered=self.life.clock(), **({"by": by} if by else {}))
            self._save()
            waited, _ = self._waits.pop(canonical_id, (None, None))
        card = {"id": canonical_id, "what": row["what"], "state": state, "reason": reason}
        self.life.chats.record(MAIN, "approval", **card)
        if row["chat"] != MAIN:
            self.life.chats.record(row["chat"], "approval", **card)
        sync_cb = getattr(self.life, "_on_approval_board_sync", None)
        if callable(sync_cb):
            try:
                sync_cb(chat=row["chat"], req_id=canonical_id, state=state, label="")
            except Exception:
                pass
        self._sync_resolution_to_host(canonical_id, state, reason, by=by, scope=scope)
        if waited is not None:
            waited.set()

    def _channel_context(self, row: dict) -> tuple[str, str, str, str]:
        """Collect 0-LLM identity, chat title, place label, and recent turn context for IM delivery."""
        identity = getattr(self.life, "identity", None)
        identity_name = str(getattr(identity, "name", "") or "").strip()
        chat = str(row.get("chat") or "").strip()
        chat_title = ""
        recent_context = ""
        chats = getattr(self.life, "chats", None)
        if chat and chats is not None:
            try:
                meta = chats.meta(chat) if hasattr(chats, "meta") else {}
                if isinstance(meta, dict):
                    raw_title = str(meta.get("title") or "").strip()
                    if raw_title and raw_title.lower() != "new chat":
                        chat_title = raw_title
            except Exception:
                pass
            if not chat_title and chat == MAIN:
                chat_title = "Main"
            try:
                records = chats.read(chat, limit=30) if hasattr(chats, "read") else []
                for rec in reversed(records or ()):
                    if not isinstance(rec, dict):
                        continue
                    ev = rec.get("event")
                    if ev not in ("commentary", "user"):
                        continue
                    txt = " ".join(str(rec.get("text") or "").split()).strip()
                    if txt:
                        recent_context = txt
                        break
            except Exception:
                pass
        place_id = str(row.get("place") or "").strip()
        place_label = place_id
        if place_id:
            places = getattr(self.life, "places", None)
            if isinstance(places, dict):
                found = places.get(place_id)
                found_row = getattr(found, "row", None) if found is not None else None
                if isinstance(found_row, dict) and found_row.get("name"):
                    place_label = str(found_row["name"]).strip()
        return identity_name, chat_title, place_label, recent_context

    def _to_channel(self, row, summary: str = "") -> None:
        """To the owner's private chat in each channel with a bound owner; allocates a
        short channel reply code ONLY when at least one external plain-text channel is online."""
        targets = []
        for place in list(self.life.places.values()):
            owner = (getattr(place, "row", {}) or {}).get("owner")
            messages = (self.life.channel_kinds.get(place.id) or {}).get("messages") or {}
            send = messages.get("send")
            if owner and send and hasattr(place, "act") and getattr(place, "online", False):
                targets.append((place, send, messages, owner))
        if not targets:
            return
        card_payload = None
        if isinstance(row, str):
            text = row
        else:
            with self._lock:
                ch_code = row.get("channel_code") or self._channel_code()
                row["channel_code"] = ch_code
                self._save()
            identity_name, chat_title, place_label, recent_context = self._channel_context(row)
            text = format_channel_approval(
                ch_code,
                row,
                summary=summary,
                identity_name=identity_name,
                chat_title=chat_title,
                place_label=place_label,
                recent_context=recent_context,
            )
            card_payload = format_channel_approval_card(
                ch_code,
                row,
                summary=summary,
                identity_name=identity_name,
                chat_title=chat_title,
                place_label=place_label,
                recent_context=recent_context,
            )
        for place, send, messages, owner in targets:
            used_verb = send
            outcome = None
            if card_payload is not None:
                card_verb, card_keys = _resolve_send_card(place, send, messages)
                if card_verb:
                    card_args = {k: v for k, v in card_payload.items() if k in card_keys and v}
                    try:
                        card_outcome = place.act(card_verb, card_args, f"private:{owner}")
                    except Exception as error:
                        card_outcome = {"end": "failed", "reason": {"code": "harness.error",
                                                                    "text": f"{type(error).__name__}: {error}"}}
                    if card_outcome.get("end") in ("done", "unknown"):
                        used_verb = card_verb
                        outcome = card_outcome
            if outcome is None:
                try:
                    outcome = place.act(send, {"text": text}, f"private:{owner}")
                except Exception as error:
                    outcome = {"end": "failed", "reason": {"code": "harness.error",
                                                           "text": f"{type(error).__name__}: {error}"}}
            if outcome.get("end") != "done":
                self.life.chats.record(MAIN, "outcome", verb=used_verb, channel=place.id, **outcome_fields(outcome))

    # System notifications: four kinds only.

    def notify(self, kind, title, body, *, chat=None) -> dict | None:
        if kind not in NOTIFY:
            return None
        from harness.sdk import Settings, data

        try:
            on = Settings(data()).get().get("general", {}).get("notifications", True)
        except Exception:
            on = True
        if not on:
            return None
        with self._lock:
            row = {"id": (self.notes[-1]["id"] + 1) if self.notes else 1, "kind": kind, "title": title, "body": body,
                   "chat": chat, "identity": self.life.identity.id, "time": self.life.clock()}
            self.notes.append(row)
            self._save()
        return row

    def notifications(self, after=0) -> list:
        return [row for row in self.notes if row["id"] > int(after or 0)]
