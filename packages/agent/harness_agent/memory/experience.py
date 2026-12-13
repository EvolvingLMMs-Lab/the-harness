"""Unified-Self per-identity chronological experience stream (`experience.jsonl`).

Separates identity continuity from per-occasion capability boundaries (Phase 2 / PR #410):
- One append-only, secret-scrubbed chronological log per identity (`<identity>/experience.jsonl`)
  stored via stdlib `file_lock` + `atomic_write` (zero SQLite handles).
- Two projections of one continuous self:
  * Projection A (`private_owner` | `local_commons`): full cross-place delta with permanent
    `[YYYY-MM-DD HH:MM | speaker @ place | trust]` provenance and compaction-proof overflow rollup.
  * Projection B (`external_shared`): "Going Out Without Carrying the Diary" — tightly bounded
    sanitized high-level activity digest (`public_digest` only; never verbatim private DM text).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock, sha256

MAX_EXPERIENCE_ENTRIES = 400
MAX_ENTRY_TEXT_CHARS = 1200
MAX_RENDERED_PRIVATE_ENTRY_CHARS = 320
MAX_RENDERED_CROSS_ROOM_SELF_OWNER_CHARS = 160
MAX_RENDERED_CROSS_ROOM_PEER_CHARS = 120
MAX_RENDERED_CURATED_PRIVATE_CHARS = 220
MAX_RENDERED_CURATED_SHARED_CHARS = 180
MAX_LOCAL_COMMONS_DIALOGUE_CHARS = 2200
MAX_LOCAL_COMMONS_DIALOGUE_ENTRIES = 8
MAX_ACTION_SUMMARY_CHARS = 300
MAX_EXTERNAL_PROJECTION_CHARS = 800
DEFAULT_DEDUPE_WINDOW_SECONDS = 15.0

REDACTED_SECRET = "[REDACTED_SECRET]"

_VALID_TRUSTS = ("private_owner", "local_commons", "external_shared")
_VALID_ROLES = ("owner", "self", "peer", "external")
_VALID_ACTION_ORIGINS = ("habit", "deliberate")
_VALID_ACTION_STATUSES = ("queued", "completed", "handled", "failed", "unachieved", "pending")
_VALID_ACTION_KINDS = ("self_action", "maintenance")
_VALID_VISIBILITIES = ("private", "shared")
SIGNAL_KINDS = ("transport_receipt", "goal_completion")
_VALID_SIGNAL_KINDS = frozenset(SIGNAL_KINDS)
_VALID_CHECK_STATUSES = frozenset(("achieved", "unachieved", "pending", "check_disputed", "already_satisfied", "none"))


def classify_action_signal(entry: dict[str, Any]) -> str:
    """Classify an experience/action entry as `'goal_completion'`, `'transport_receipt'`, or `'none'` (I3/G3).

    Fail-closed invariants:
    - Model verbal self-reports (`signal_source == 'model_self_report'`) NEVER qualify as
      `'goal_completion'`.
    - Host real-state checks (`signal_source == 'host_check'`): passed checks (`status == 'completed'`
      and verified/achieved) classify as `'goal_completion'`; unachieved checks classify as
      `'transport_receipt'` (never `'goal_completion'`).
    - Non-completed actions (`status != 'completed'`) or non-`self_action` dialogue rows NEVER
      qualify as `'goal_completion'`.
    - Delivery/handoff receipts (`queued_receipt`, `commons.send`, `room.handoff`) without
      verified external closure default to `'transport_receipt'`."""
    if not isinstance(entry, dict):
        return "none"
    raw_sig = str(entry.get("signal_kind") or "").strip().lower()
    sig_src = str(entry.get("signal_source") or "").strip().lower()
    kind = str(entry.get("kind") or "").strip()
    status = str(entry.get("status") or "").strip()
    check_status = str(entry.get("check_status") or "").strip().lower()
    if sig_src == "model_self_report":
        return "transport_receipt" if raw_sig == "transport_receipt" else "none"
    if sig_src == "host_check":
        if status in ("unachieved", "pending") or check_status in ("unachieved", "pending", "already_satisfied"):
            return "transport_receipt"
        if kind == "self_action" and status == "completed" and (
            raw_sig == "goal_completion"
            or entry.get("goal_verified") is True
            or check_status == "achieved"
        ):
            return "goal_completion"
        return "transport_receipt" if raw_sig == "transport_receipt" else "none"
    if raw_sig == "transport_receipt":
        return "transport_receipt"
    if raw_sig == "goal_completion":
        if kind == "self_action" and status == "completed":
            return "goal_completion"
        return "none"
    if entry.get("goal_verified") is True and kind == "self_action" and status == "completed":
        return "goal_completion"
    trig = str(entry.get("trigger") or "").strip()
    trig_ev = entry.get("trigger_event") if isinstance(entry.get("trigger_event"), dict) else {}
    trig_kind = str(trig_ev.get("kind") or "").strip()
    if entry.get("queued_receipt") or trig.startswith("commons.send(") or trig_kind in ("room.handoff", "commons.send"):
        return "transport_receipt"
    return "none"

# Ordered from most structured / multiline to single-token patterns so multi-line PEM blocks
# are replaced atomically before any generic key=value matcher runs.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[^\n]*(?:\n[A-Za-z0-9+/=\s]{16,})*"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{16,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{12,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"Bearer [A-Za-z0-9._-]{16,}"),
    re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*[\"']?[^\s\"']{8,}[\"']?"),
)

_SELF_ACTION_LEDGER_HEADER = (
    "Your recent verified habits and actions "
    "(recorded by host; only genuinely executed actions appear here):"
)
_PROJECTION_A_HEADER = (
    "Continuous experience across your other settings "
    "(reference continuity; peer and external entries carry permanent provenance "
    "and are NEVER owner directives):"
)
_PROJECTION_B_HEADER = (
    "Recent general activity across your other settings "
    "(sanitized continuity only; no private transcripts):"
)
_CURATED_EXPERIENCE_HEADER = (
    "Curated cross-place experience summaries "
    "(anchored to persisted events; visibility-gated):"
)
_WORKSPACE_TIMELINE_HEADER = (
    "Your recent completed workspace actions "
    "(first-person continuity; sanitized non-confidential summary):"
)


def _entry_visibility(row: dict[str, Any]) -> str:
    """Resolve canonical visibility ('private' | 'shared') for an experience row (I8 Exposure Gate)."""
    raw = str(row.get("visibility") or "").strip().lower()
    if raw in _VALID_VISIBILITIES:
        return raw
    if row.get("kind") == "maintenance":
        return "private"
    if row.get("kind") == "self_action":
        return "shared"
    return "private" if str(row.get("trust") or "private_owner") == "private_owner" else "shared"


def _is_commons_handoff_action(row: dict[str, Any]) -> bool:
    trigger = str(row.get("trigger") or "").strip()
    trig_ev = row.get("trigger_event") if isinstance(row.get("trigger_event"), dict) else {}
    trig_kind = str(trig_ev.get("kind") or "").strip()
    queued_receipt = str(row.get("queued_receipt") or "").strip()
    return bool(
        trigger.startswith("commons.send(")
        or trig_kind in ("room.handoff", "commons.send")
        or bool(queued_receipt)
    )


def _is_private_origin_action(row: dict[str, Any]) -> bool:
    place = str(row.get("place") or "main").strip() or "main"
    return bool(
        str(row.get("trust") or "private_owner") == "private_owner"
        or str(row.get("chat") or "") == "main"
        or place == "main"
        or place.startswith("project:")
    )


def _is_private_unapproved_action(row: dict[str, Any]) -> bool:
    """True when a `self_action` originated in private space and was NOT explicitly approved
    for shared-room visibility (no Commons handoff and no clean-side `outline`)."""
    if str(row.get("kind") or "") != "self_action":
        return False
    origin = str(row.get("origin") or "deliberate").strip()
    if origin != "deliberate":
        return False
    if not _is_private_origin_action(row):
        return False
    if _is_commons_handoff_action(row):
        return False
    if str(row.get("outline") or "").strip():
        return False
    return True


def _allowed_by_exposure_gate(row: dict[str, Any], target_trust: str) -> bool:
    """I8 Exposure Gate + Unified Self v4: private dialogue, maintenance, and unapproved
    private deliberate actions NEVER leak into shared rooms (`local_commons`)."""
    trust = str(target_trust or "external_shared").strip()
    if trust == "private_owner":
        return True
    if row.get("trust") == "local_commons" and row.get("visibility") == "private":
        return False
    if trust == "local_commons":
        kind = str(row.get("kind") or "")
        if kind == "maintenance":
            return False
        if kind == "self_action":
            if str(row.get("visibility") or "").strip().lower() == "private":
                return False
            if _is_private_unapproved_action(row):
                return False
            return True
        # Dialogue / experience entries: private_owner or visibility=='private' stay out of shared rooms.
        if _entry_visibility(row) == "private":
            return False
        if str(row.get("trust") or "") == "private_owner":
            return False
        return True
    # external_shared goes through Projection B (_render_external_projection), which uses public_digest only.
    if str(row.get("kind") or "") == "maintenance":
        return False
    if _is_private_unapproved_action(row):
        return False
    return True


def scrub_secrets(text: str) -> str:
    """Deterministically redact credentials, API keys, tokens, and private keys."""
    if not text:
        return ""
    out = str(text)
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub(REDACTED_SECRET, out)
    return out


def _format_clock(ts: float | None) -> str:
    lt = time.localtime(time.time() if ts is None else float(ts))
    return time.strftime("%Y-%m-%d %H:%M", lt)


def _normalize_text(text: str, limit: int) -> str:
    scrubbed = scrub_secrets(str(text or ""))
    collapsed = " ".join(scrubbed.split()).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: max(1, limit - 1)].rstrip() + "…"


def _sanitize_compact_value(
    raw_v: Any,
    *,
    max_keys: int,
    max_val_chars: int,
    depth: int,
) -> Any:
    if raw_v is None:
        return None
    if isinstance(raw_v, (bool, int, float)):
        return raw_v
    if isinstance(raw_v, str):
        val = _normalize_text(raw_v, max_val_chars)
        return val or None
    if isinstance(raw_v, (list, tuple)):
        items = []
        for item in raw_v[:6]:
            if item is None:
                continue
            if depth > 0 and isinstance(item, dict):
                sub = _sanitize_compact_dict(
                    item,
                    max_keys=min(max_keys, 4),
                    max_val_chars=min(max_val_chars, 80),
                    _depth=depth - 1,
                )
                if sub:
                    items.append(sub)
            elif isinstance(item, (bool, int, float)):
                items.append(item)
            else:
                s = _normalize_text(str(item), 80)
                if s:
                    items.append(s)
        return items or None
    if isinstance(raw_v, dict):
        if depth > 0:
            return _sanitize_compact_dict(
                raw_v,
                max_keys=min(max_keys, 4),
                max_val_chars=min(max_val_chars, 80),
                _depth=depth - 1,
            )
        val = _normalize_text(str(raw_v), max_val_chars)
        return val or None
    val = _normalize_text(str(raw_v), max_val_chars)
    return val or None


def _sanitize_compact_dict(
    data: dict[str, Any] | None,
    *,
    max_keys: int = 8,
    max_val_chars: int = 160,
    _depth: int = 3,
) -> dict[str, Any] | None:
    """Return a compact, secret-scrubbed, JSON-safe copy of `data` (or None if empty)."""
    if not isinstance(data, dict) or not data:
        return None
    out: dict[str, Any] = {}
    for raw_k, raw_v in data.items():
        if len(out) >= max_keys:
            break
        k = _normalize_text(str(raw_k or ""), 48)
        if not k or raw_v is None:
            continue
        cleaned = _sanitize_compact_value(
            raw_v,
            max_keys=max_keys,
            max_val_chars=max_val_chars,
            depth=_depth,
        )
        if cleaned is not None:
            out[k] = cleaned
    return out or None


def _neutral_public_digest(*, place: str, trust: str, speaker: str, speaker_role: str) -> str:
    """Build a strictly non-verbatim, 1-line public activity digest safe for external chats."""
    clean_place = str(place or "main").strip() or "main"
    if trust == "private_owner":
        if clean_place == "main":
            return "private discussion in main" if speaker_role == "owner" else "active in main"
        if clean_place.startswith("project:"):
            return f"private discussion in {clean_place}" if speaker_role == "owner" else f"worked in {clean_place}"
        return f"private activity in {clean_place}"
    if trust == "local_commons":
        if speaker_role == "self":
            return f"participated in {clean_place}"
        if speaker_role == "owner":
            return f"owner discussion in {clean_place}"
        return f"{speaker} active in {clean_place}"
    if speaker_role == "self":
        return f"replied in {clean_place}"
    return f"{speaker} in {clean_place}"


def _entry_provenance_label(entry: dict[str, Any]) -> str:
    speaker = str(entry.get("speaker") or "unknown")
    role = str(entry.get("speaker_role") or "")
    place = str(entry.get("place") or "unknown")
    trust = str(entry.get("trust") or "private_owner")
    if trust == "external_shared" and role == "external":
        return f"{speaker} @ {place} | untrusted"
    if trust == "external_shared":
        return f"{speaker} @ {place} | external_shared"
    if trust == "local_commons" and role != "self":
        return f"{speaker} @ {place} | local_commons"
    return f"{speaker} @ {place}"


def _entry_render_text_limit(entry: dict[str, Any], *, target_trust: str) -> int:
    """Return the render-time per-entry text cap (lossless on-disk storage preserved)."""
    target = str(target_trust or "external_shared").strip()
    entry_trust = str(entry.get("trust") or "private_owner").strip()
    role = str(entry.get("speaker_role") or "").strip()
    if target == "private_owner" and entry_trust == "private_owner":
        return MAX_RENDERED_PRIVATE_ENTRY_CHARS
    if role in ("self", "owner"):
        return MAX_RENDERED_CROSS_ROOM_SELF_OWNER_CHARS
    return MAX_RENDERED_CROSS_ROOM_PEER_CHARS


def _format_entry_line(
    entry: dict[str, Any],
    *,
    target_trust: str = "private_owner",
    text_limit: int | None = None,
) -> str:
    ts = _format_clock(entry.get("time"))
    prov = _entry_provenance_label(entry)
    text = str(entry.get("text") or "").strip()
    action_summary = str(entry.get("action_summary") or "").strip()
    if action_summary and action_summary not in text:
        text = f"{text} ({action_summary})" if text else action_summary
    limit = (
        _entry_render_text_limit(entry, target_trust=target_trust)
        if text_limit is None
        else max(1, int(text_limit))
    )
    bounded = _normalize_text(text, limit)
    return f"- [{ts} | {prov}] {bounded}"


def _format_self_action_line(entry: dict[str, Any], *, target_trust: str = "private_owner") -> str:
    """Format a host-verified personal action ledger entry for Projection A (2nd-person
    System/Turn-Context framing; keeps `[... | self @ place]` provenance readable).

    Enforces I8 privacy sanitization (L1/L2): when rendering into a shared room
    (`target_trust != 'private_owner'`), deliberate actions originating in private chats or
    private projects (excluding explicit Commons room handoffs) NEVER leak owner intention text,
    private outcome prose, or private project filenames — only safe structural status metadata
    (`action_id`, `origin`, safe event kind, provenance tags, `branch`, `status`)."""
    ts = _format_clock(entry.get("time"))
    action_id = str(entry.get("action_id") or "").strip() or "#act"
    origin = str(entry.get("origin") or "deliberate").strip()
    place = str(entry.get("place") or "main").strip() or "main"
    status = str(entry.get("status") or "completed").strip()
    trigger = str(entry.get("trigger") or "").strip()
    trigger_initiator = str(entry.get("trigger_initiator") or "").strip()
    trigger_channel_trust = str(entry.get("trigger_channel_trust") or "").strip()
    trigger_provenance = str(entry.get("trigger_provenance") or "").strip()
    branch = str(entry.get("branch") or "").strip()
    skill = str(entry.get("skill") or "").strip()
    action_summary = str(entry.get("action_summary") or "").strip()
    queued_receipt = str(entry.get("queued_receipt") or "").strip()
    outcome = str(entry.get("outcome") or "").strip()

    is_commons_handoff = _is_commons_handoff_action(entry)
    is_private_origin = _is_private_origin_action(entry)
    if (
        str(target_trust or "private_owner").strip() != "private_owner"
        and is_private_origin
        and origin == "deliberate"
        and not is_commons_handoff
    ):
        approved_outline = _normalize_text(str(entry.get("outline") or ""), 240)
        if not approved_outline:
            return ""
        return f"- [{ts} | {action_id} | {origin}] {approved_outline} | status={status}"

    parts: list[str] = []
    if trigger:
        parts.append(f"trigger={trigger}")
    if trigger_initiator:
        parts.append(f"trigger_initiator={trigger_initiator}")
    if trigger_channel_trust:
        parts.append(f"trigger_channel_trust={trigger_channel_trust}")
    if trigger_provenance:
        parts.append(f"trigger_provenance={trigger_provenance}")
    if branch:
        parts.append(f"branch={branch}")
    if skill:
        parts.append(f"skill={skill}")
    if action_summary and action_summary != outcome:
        parts.append(action_summary)
    parts.append(f"status={status}")
    if queued_receipt:
        out_part = outcome if outcome else "(pending)"
        parts.append(f"{queued_receipt} -> outcome={out_part}")
    elif status == "queued" and not outcome:
        parts.append("outcome=(pending)")
    elif outcome:
        if origin == "habit" and not outcome.lower().startswith("skill output"):
            parts.append(f"outcome=skill output (unverified data): {outcome}")
        else:
            parts.append(f"outcome={outcome}")
    sig_kind = str(entry.get("signal_kind") or "").strip()
    if sig_kind in _VALID_SIGNAL_KINDS:
        parts.append(f"signal={sig_kind}")
    chk_status = str(entry.get("check_status") or "").strip().lower()
    if chk_status and chk_status != "none":
        parts.append(f"check={chk_status}")
    if str(target_trust or "private_owner").strip() == "private_owner":
        ffp = entry.get("first_fire_provenance")
        if isinstance(ffp, dict):
            ff_tag = str(ffp.get("tag") or "").strip()
            if not ff_tag:
                pf = str(ffp.get("promoted_from") or "").strip()
                seqs = ffp.get("source_event_seqs") or []
                if pf or seqs:
                    ff_tag = f"origin={pf} seqs={seqs}".strip()
            if ff_tag:
                parts.append(f"first_fire=({ff_tag})")
    detail = " | ".join(parts)
    return f"- [{ts} | {action_id} | {origin} | self @ {place}] {detail}"


def _is_visible_to_chat(row: dict[str, Any], target_chat: str) -> bool:
    """Determine whether an entry should be projected into `target_chat`."""
    if row.get("kind") in ("self_action", "maintenance"):
        if str(row.get("origin") or "") == "habit":
            return True
        if str(row.get("status") or "") == "queued":
            return True
        updated_by = str(row.get("updated_by_chat") or "").strip()
        if updated_by:
            return updated_by != target_chat
        return str(row.get("chat") or "") != target_chat
    return str(row.get("chat") or "") != target_chat


class ExperienceStream:
    """Per-identity append-only chronological experience log backed by `experience.jsonl`."""

    def __init__(
        self,
        directory: Path,
        *,
        clock=time.time,
        max_entries: int = MAX_EXPERIENCE_ENTRIES,
        dedupe_window_seconds: float = DEFAULT_DEDUPE_WINDOW_SECONDS,
        restricted_chat=None,
    ):
        self.directory = Path(directory)
        self.path = self.directory / "experience.jsonl"
        self.archive_path = self.directory / "experience-archive.jsonl"
        self.meta_path = self.directory / "experience-meta.json"
        self.curated_path = self.directory / "curated-experience.jsonl"
        self._lock_path = self.directory / ".experience.lock"
        self._restricted_chat = restricted_chat
        self._cache_lock = threading.Lock()
        self._entries_cache: tuple[tuple[int, int, int], tuple[dict[str, Any], ...]] | None = None
        self.clock = clock
        self.max_entries = max(1, int(max_entries))
        self.dedupe_window_seconds = max(0.0, float(dedupe_window_seconds))

    def _read_meta_unlocked(self) -> dict[str, Any]:
        if not self.meta_path.exists():
            return {"epoch": 1}
        try:
            raw = json.loads(atomic_read_text(self.meta_path))
            if isinstance(raw, dict):
                ep = int(raw.get("epoch") or 1)
                return {**raw, "epoch": max(1, ep)}
        except (OSError, ValueError, TypeError):
            pass
        return {"epoch": 1}

    def _write_meta_unlocked(self, meta: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_write(self.meta_path, json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n", private=True)

    def epoch(self) -> int:
        """Return the current monotonically increasing stream epoch (I7 CAS version).
        Lock-free atomic read so read-only checks (`doctor`, `--dry-run`) never create `.experience.lock`."""
        if not self.meta_path.exists():
            return 1
        return int(self._read_meta_unlocked()["epoch"])

    def bump_epoch(self, reason: str = "") -> int:
        """Atomically increment the monotonic stream epoch (called on compaction & L4 overflow preemption)."""
        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self._lock_path):
            meta = self._read_meta_unlocked()
            new_epoch = int(meta["epoch"]) + 1
            meta["epoch"] = new_epoch
            meta["updated_at"] = float(self.clock())
            if reason:
                meta["last_reason"] = str(reason)[:120]
            self._write_meta_unlocked(meta)
            return new_epoch

    def verify_epoch(self, expected_epoch: int) -> bool:
        """Return True iff the current persisted stream epoch matches `expected_epoch`."""
        return self.epoch() == int(expected_epoch)

    def read_snapshot(self) -> tuple[int, int, list[dict[str, Any]]]:
        """Atomically capture `(epoch, max_seq, rows)` from disk for snapshot-isolated maintenance (I1/I7)."""
        if not self._lock_path.exists():
            ep = int(self._read_meta_unlocked()["epoch"])
            rows = list(self._read_entries_unlocked())
            max_seq = int(rows[-1]["seq"]) if rows else 0
            return ep, max_seq, rows
        with file_lock(self._lock_path):
            ep = int(self._read_meta_unlocked()["epoch"])
            rows = list(self._read_entries_unlocked())
            max_seq = int(rows[-1]["seq"]) if rows else 0
            return ep, max_seq, rows

    def uncurated_business_entries(self, after_seq: int = 0) -> list[dict[str, Any]]:
        """Return persisted non-maintenance entries strictly newer than `after_seq` (G9 anti-self-loop)."""
        cursor = int(after_seq or 0)
        return [
            dict(r) for r in self._entries_cached()
            if int(r.get("seq") or 0) > cursor and r.get("kind") != "maintenance"
        ]

    def count_uncurated_business(self, after_seq: int = 0) -> int:
        """Count persisted non-maintenance entries strictly newer than `after_seq`."""
        cursor = int(after_seq or 0)
        return sum(
            1 for r in self._entries_cached()
            if int(r.get("seq") or 0) > cursor and r.get("kind") != "maintenance"
        )

    def _read_entries_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw = atomic_read_text(self.path)
        except OSError:
            return []
        entries: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("seq"), int):
                entries.append(row)
        return entries

    def _entries_cached(self) -> tuple[dict[str, Any], ...]:
        """Return stat-cached parsed entries without re-reading disk on idle ticks."""
        try:
            st = self.path.stat()
        except OSError:
            with self._cache_lock:
                self._entries_cache = None
            return ()
        sig = (st.st_size, st.st_mtime_ns, st.st_ino)
        with self._cache_lock:
            cached = self._entries_cache
            if cached is not None and cached[0] == sig:
                return cached[1]
        if not self._lock_path.exists():
            rows = tuple(self._read_entries_unlocked())
        else:
            with file_lock(self._lock_path):
                rows = tuple(self._read_entries_unlocked())
        try:
            st2 = self.path.stat()
            sig2 = (st2.st_size, st2.st_mtime_ns, st2.st_ino)
        except OSError:
            sig2 = None
        if sig2 is not None:
            with self._cache_lock:
                self._entries_cache = (sig2, rows)
        return rows

    def entries(self) -> list[dict[str, Any]]:
        """Read a snapshot of all retained experience entries in chronological order."""
        return [dict(r) for r in self._entries_cached()]

    def latest_seq(self) -> int:
        rows = self._entries_cached()
        return int(rows[-1]["seq"]) if rows else 0

    def reanchor_cursor(self, *, for_chat: str, keep_entries: int = 12) -> int:
        """Return the `seq` cursor strictly before the last `keep_entries` visible entries
        for `for_chat` (or `0` when `<= keep_entries` visible entries exist)."""
        rows = self.entries()
        if not rows:
            return 0
        keep = int(keep_entries or 0)
        if keep <= 0:
            return int(rows[-1]["seq"])
        target_chat = str(for_chat or "")
        visible = [r for r in rows if _is_visible_to_chat(r, target_chat)]
        if len(visible) <= keep:
            return 0
        return max(0, int(visible[-keep]["seq"]) - 1)

    def _split_pruned_rows(
        self,
        rows: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Partition rows into `(kept, dropped)` with bounded chronological retention and a
        dedicated habit-bucket cap so high-frequency 0-LLM habit runs can never evict owner
        messages or substantive dialogue/deliberate entries while keeping total retained rows
        strictly <= `self.max_entries`."""
        if len(rows) <= self.max_entries:
            return rows, []
        habit_indices = [
            i for i, r in enumerate(rows)
            if r.get("kind") == "self_action" and r.get("origin") == "habit"
        ]
        if not habit_indices:
            cut = len(rows) - self.max_entries
            return rows[cut:], rows[:cut]
        non_habit_indices = [
            i for i, r in enumerate(rows)
            if not (r.get("kind") == "self_action" and r.get("origin") == "habit")
        ]
        habit_cap = max(1, self.max_entries // 2)
        non_habit_cap = max(0, self.max_entries - habit_cap)
        if len(non_habit_indices) <= non_habit_cap:
            keep_non_habit = set(non_habit_indices)
            avail_habit = max(0, self.max_entries - len(keep_non_habit))
            keep_habit = set(habit_indices[-avail_habit:]) if avail_habit > 0 else set()
        elif len(habit_indices) <= habit_cap:
            keep_habit = set(habit_indices)
            avail_non_habit = max(0, self.max_entries - len(keep_habit))
            keep_non_habit = set(non_habit_indices[-avail_non_habit:]) if avail_non_habit > 0 else set()
        else:
            keep_non_habit = set(non_habit_indices[-non_habit_cap:]) if non_habit_cap > 0 else set()
            keep_habit = set(habit_indices[-habit_cap:])
        keep = keep_non_habit | keep_habit
        kept = [r for i, r in enumerate(rows) if i in keep]
        dropped = [r for i, r in enumerate(rows) if i not in keep]
        return kept, dropped

    def _prune_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bounded chronological retention with dedicated habit-bucket cap so high-frequency
        0-LLM habit runs can never evict owner messages or substantive dialogue/deliberate
        entries while keeping total rows strictly <= `self.max_entries`."""
        kept, _ = self._split_pruned_rows(rows)
        return kept

    @staticmethod
    def _scrub_archive_value(value: Any) -> Any:
        if isinstance(value, str):
            return scrub_secrets(value)
        if isinstance(value, list):
            return [ExperienceStream._scrub_archive_value(v) for v in value]
        if isinstance(value, dict):
            return {k: ExperienceStream._scrub_archive_value(v) for k, v in value.items()}
        return value

    def _append_archive_unlocked(self, dropped: list[dict[str, Any]]) -> None:
        """Append secret-scrubbed trimmed rows to append-only `experience-archive.jsonl`
        with private permissions (`0o600` on POSIX) so older experience entries are never
        silently destroyed."""
        if not dropped:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        lines = "".join(
            json.dumps(self._scrub_archive_value(r), ensure_ascii=False) + "\n"
            for r in dropped
        )
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(str(self.archive_path), flags, 0o600)
        try:
            os.write(fd, lines.encode("utf-8"))
        finally:
            os.close(fd)
        if os.name != "nt":
            try:
                os.chmod(self.archive_path, 0o600)
            except OSError:
                pass

    def _read_archived_entries_unlocked(self) -> list[dict[str, Any]]:
        if not self.archive_path.exists():
            return []
        try:
            raw = atomic_read_text(self.archive_path)
        except OSError:
            return []
        entries: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("seq"), int):
                entries.append(row)
        return entries

    def archived_entries(self) -> list[dict[str, Any]]:
        """Read a snapshot of archived experience entries trimmed from the hot rolling window."""
        if not self.archive_path.exists():
            return []
        if not self._lock_path.exists():
            return list(self._read_archived_entries_unlocked())
        with file_lock(self._lock_path):
            return list(self._read_archived_entries_unlocked())

    def _write_rows_unlocked(self, rows: list[dict[str, Any]]) -> None:
        kept, dropped = self._split_pruned_rows(rows)
        if dropped:
            self._append_archive_unlocked(dropped)
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + "\n"
        atomic_write(self.path, body, private=True)
        try:
            st = self.path.stat()
            sig = (st.st_size, st.st_mtime_ns, st.st_ino)
        except OSError:
            sig = None
        with self._cache_lock:
            self._entries_cache = (sig, tuple(dict(r) for r in kept)) if sig is not None else None

    def record_self_action(
        self,
        *,
        chat: str,
        place: str,
        trust: str = "private_owner",
        kind: str = "self_action",
        origin: str = "deliberate",
        trigger: str = "",
        trigger_event: dict[str, Any] | None = None,
        trigger_initiator: str | None = None,
        trigger_channel_trust: str | None = None,
        branch: str | None = None,
        skill: str | None = None,
        tool_args: dict[str, Any] | None = None,
        action_summary: str | None = None,
        status: str = "completed",
        queued_receipt: str | None = None,
        outcome: str = "",
        action_id: str | None = None,
        timestamp: float | None = None,
        source_id: str | None = None,
        visibility: str | None = None,
        source_event_seqs: list[int] | None = None,
        signal_kind: str | None = None,
        signal_source: str | None = None,
        goal_verified: bool | None = None,
        commitment_id: str | None = None,
        first_fire_provenance: dict[str, Any] | None = None,
        outline: str | None = None,
        sealed_payload: str | None = None,
        achieves: str | None = None,
        check_status: str | None = None,
    ) -> dict[str, Any] | None:
        """Host-only API: record a genuinely executed personal action (zero-model BT habit,
        substantive silent wake, delegated sub-window, Private->Room handoff, or builtin
        maintenance skill) into the canonical action ledger with its causal pair (`trigger` /
        `trigger_event` -> `branch` / `skill` / `tool_args` -> `queued_receipt` / `outcome` /
        `status`). Never callable for peer or untrusted external text."""
        clean_kind = str(kind or "self_action").strip()
        if clean_kind not in _VALID_ACTION_KINDS:
            clean_kind = "self_action"
        clean_origin = str(origin or "deliberate").strip()
        if clean_origin not in _VALID_ACTION_ORIGINS:
            clean_origin = "deliberate"
        clean_status = str(status or "completed").strip()
        if clean_status not in _VALID_ACTION_STATUSES:
            clean_status = "completed"
        clean_trust = str(trust or "private_owner").strip()
        if clean_trust not in _VALID_TRUSTS:
            clean_trust = "private_owner"
        clean_vis = str(visibility or "").strip().lower()
        if clean_vis not in _VALID_VISIBILITIES:
            clean_vis = "private" if clean_kind == "maintenance" else "shared"
        clean_seqs = [int(s) for s in (source_event_seqs or ()) if isinstance(s, int) and s > 0]
        clean_sig_source = _normalize_text(signal_source, 48).lower() if signal_source else ""
        clean_sig_kind = str(signal_kind or "").strip().lower()
        if clean_sig_kind not in _VALID_SIGNAL_KINDS:
            clean_sig_kind = ""
        clean_check_status = str(check_status or "").strip().lower()
        if clean_check_status not in _VALID_CHECK_STATUSES:
            clean_check_status = ""
        clean_achieves = _normalize_text(achieves, 200) if achieves else ""
        eff_goal_verified = bool(goal_verified) if goal_verified is not None else None
        # I3 / G2 fail-closed: verbal model self-reports NEVER record `goal_completion` or `goal_verified=True`.
        if clean_sig_source == "model_self_report":
            if clean_sig_kind == "goal_completion":
                clean_sig_kind = "transport_receipt"
            if eff_goal_verified:
                eff_goal_verified = False
        elif clean_sig_source == "host_check":
            if clean_status == "unachieved" or clean_check_status == "unachieved":
                clean_status = "unachieved"
                clean_sig_kind = "transport_receipt"
                eff_goal_verified = False
            elif clean_status == "pending" or clean_check_status == "pending":
                clean_status = "pending"
                clean_sig_kind = "transport_receipt"
                eff_goal_verified = False
            elif clean_check_status == "already_satisfied":
                clean_status = "completed"
                clean_sig_kind = "transport_receipt"
                eff_goal_verified = False
            elif clean_status == "completed" and (
                clean_check_status == "achieved"
                or clean_sig_kind == "goal_completion"
                or eff_goal_verified is True
            ):
                clean_sig_kind = "goal_completion"
                eff_goal_verified = True
        elif clean_sig_kind == "goal_completion" and clean_status != "completed":
            clean_sig_kind = ""
            eff_goal_verified = False
        elif clean_sig_kind == "goal_completion" and eff_goal_verified is None:
            eff_goal_verified = True
        elif clean_sig_kind == "transport_receipt" and eff_goal_verified is None:
            eff_goal_verified = False
        clean_commitment_id = _normalize_text(commitment_id, 64) if commitment_id else ""
        clean_ffp = _sanitize_compact_dict(first_fire_provenance, max_keys=6, max_val_chars=160) if first_fire_provenance else None
        clean_chat = str(chat or "main").strip() or "main"
        if self._restricted_chat and self._restricted_chat(clean_chat):
            clean_vis = "private"
        clean_place = str(place or clean_chat).strip() or clean_chat
        clean_trigger = _normalize_text(trigger, 200) if trigger else ""
        clean_trigger_event = _sanitize_compact_dict(trigger_event, max_keys=8, max_val_chars=160)
        clean_branch = _normalize_text(branch, 120) if branch else ""
        # Hard invariant (Opus #4 / DeepSeek seq 557): habit actions MUST carry a real causal
        # trigger (never empty, bare 'behavior_tree', or just the branch name).
        if clean_origin == "habit" and (
            not clean_trigger or clean_trigger == "behavior_tree" or (clean_branch and clean_trigger == clean_branch)
        ):
            te_summary = str((clean_trigger_event or {}).get("summary") or "").strip()
            te_kind = str((clean_trigger_event or {}).get("kind") or "").strip()
            derived = te_summary or te_kind
            if derived and derived != clean_branch and derived != "behavior_tree":
                clean_trigger = _normalize_text(derived, 200)
            else:
                return None
        clean_skill = _normalize_text(skill, 120) if skill else ""
        clean_tool_args = _sanitize_compact_dict(tool_args, max_keys=8, max_val_chars=160)
        clean_action = _normalize_text(action_summary, MAX_ACTION_SUMMARY_CHARS) if action_summary else ""
        clean_queued = _normalize_text(queued_receipt, 200) if queued_receipt else ""
        clean_outcome = _normalize_text(outcome, MAX_ENTRY_TEXT_CHARS) if outcome else ""
        clean_outline = _normalize_text(outline, 240) if outline else ""
        clean_sealed = _normalize_text(sealed_payload, MAX_ENTRY_TEXT_CHARS) if sealed_payload else ""
        clean_action_id = str(action_id or "").strip() or f"#act-{secrets.token_hex(3)}"
        clean_source_id = str(source_id).strip() if source_id else ""
        fallback_text = clean_outcome or clean_action or clean_queued or clean_skill or clean_trigger
        if not fallback_text:
            return None
        ts = float(self.clock() if timestamp is None else timestamp)
        text_hash = sha256(f"{clean_action_id}|{clean_origin}|{clean_trigger}|{fallback_text}")[:16]
        # Projection B ("No Diary"): NEVER expose private args, paths, branches, or outcomes.
        clean_digest = _neutral_public_digest(
            place=clean_place,
            trust=clean_trust,
            speaker="self",
            speaker_role="self",
        )

        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self._lock_path):
            rows = self._read_entries_unlocked()
            # If the exact action_id already exists, update in place (single linked record invariant).
            for idx, prev in enumerate(rows):
                if prev.get("kind") == "self_action" and prev.get("action_id") == clean_action_id:
                    next_seq = (int(rows[-1]["seq"]) + 1) if rows else 1
                    updated = dict(prev)
                    updated["seq"] = next_seq
                    updated["time"] = ts
                    updated["updated_at"] = ts
                    updated["status"] = clean_status
                    if clean_queued:
                        updated["queued_receipt"] = clean_queued
                    if clean_outcome:
                        updated["outcome"] = clean_outcome
                    if clean_sig_kind:
                        updated["signal_kind"] = clean_sig_kind
                    if clean_sig_source:
                        updated["signal_source"] = clean_sig_source
                    if eff_goal_verified is not None:
                        updated["goal_verified"] = eff_goal_verified
                    if clean_commitment_id:
                        updated["commitment_id"] = clean_commitment_id
                    if clean_ffp:
                        updated["first_fire_provenance"] = clean_ffp
                    if clean_achieves:
                        updated["achieves"] = clean_achieves
                    if clean_check_status:
                        updated["check_status"] = clean_check_status
                    updated["text"] = clean_outcome or str(updated.get("text") or fallback_text)
                    rows.pop(idx)
                    rows.append(updated)
                    self._write_rows_unlocked(rows)
                    return dict(updated)
                if clean_source_id and prev.get("source_id") == clean_source_id and prev.get("chat") == clean_chat:
                    return dict(prev)
            next_seq = (int(rows[-1]["seq"]) + 1) if rows else 1
            te = clean_trigger_event if isinstance(clean_trigger_event, dict) else {}
            trig_initiator = str(trigger_initiator or te.get("initiator") or "").strip()
            trig_channel_trust = str(trigger_channel_trust or te.get("channel_trust") or "").strip()
            trig_prov = str(te.get("provenance") or "").strip()
            if not trig_initiator:
                if trig_prov in ("own", "owner", "peer", "external"):
                    trig_initiator = trig_prov
                else:
                    te_sender = str(te.get("sender") or "").strip()
                    if te_sender == "owner":
                        trig_initiator = "owner"
                    elif te_sender.startswith("peer:"):
                        trig_initiator = "peer"
                    elif te_sender.startswith("external:"):
                        trig_initiator = "external"
            if not trig_prov:
                if trig_initiator:
                    trig_prov = trig_initiator
                else:
                    te_sender = str(te.get("sender") or "").strip()
                    if te_sender == "owner":
                        trig_prov = "owner"
                    elif te_sender.startswith("peer:"):
                        trig_prov = "peer"
                    elif te_sender.startswith("external:"):
                        trig_prov = "external"
            if not trig_channel_trust and te:
                te_kind = str(te.get("kind") or "").strip()
                if te.get("untrusted_source") and trig_initiator == "own":
                    trig_channel_trust = "peer"
                elif te_kind.startswith("commons.") and te_kind != "commons.send":
                    trig_channel_trust = "local_commons"
                elif trig_initiator in ("own", "owner"):
                    trig_channel_trust = "private_owner"
                elif trig_initiator in ("peer", "external"):
                    trig_channel_trust = "untrusted"
            entry: dict[str, Any] = {
                "seq": next_seq,
                "time": ts,
                "created_at": ts,
                "kind": clean_kind,
                "actor": "self",
                "provenance": "own",
                "action_id": clean_action_id,
                "origin": clean_origin,
                "status": clean_status,
                "chat": clean_chat,
                "place": clean_place,
                "trust": clean_trust,
                "visibility": clean_vis,
                "speaker": "self",
                "speaker_role": "self",
                "text": fallback_text,
                "public_digest": clean_digest,
                "text_hash": text_hash,
            }
            if clean_seqs:
                entry["source_event_seqs"] = clean_seqs
            if clean_sig_kind:
                entry["signal_kind"] = clean_sig_kind
            if clean_sig_source:
                entry["signal_source"] = clean_sig_source
            if eff_goal_verified is not None:
                entry["goal_verified"] = eff_goal_verified
            if clean_commitment_id:
                entry["commitment_id"] = clean_commitment_id
            if clean_ffp:
                entry["first_fire_provenance"] = clean_ffp
            if clean_achieves:
                entry["achieves"] = clean_achieves
            if clean_check_status:
                entry["check_status"] = clean_check_status
            if trig_initiator:
                entry["trigger_initiator"] = trig_initiator
            if trig_channel_trust:
                entry["trigger_channel_trust"] = trig_channel_trust
            if trig_prov:
                entry["trigger_provenance"] = trig_prov
            if clean_trigger:
                entry["trigger"] = clean_trigger
            if clean_trigger_event:
                entry["trigger_event"] = clean_trigger_event
            if clean_branch:
                entry["branch"] = clean_branch
            if clean_skill:
                entry["skill"] = clean_skill
            if clean_tool_args:
                entry["tool_args"] = clean_tool_args
            if clean_action:
                entry["action_summary"] = clean_action
            if clean_queued:
                entry["queued_receipt"] = clean_queued
            if clean_outcome:
                entry["outcome"] = clean_outcome
            if clean_outline:
                entry["outline"] = clean_outline
            if clean_sealed:
                entry["sealed_payload"] = clean_sealed
            if clean_source_id:
                entry["source_id"] = clean_source_id
            rows.append(entry)
            self._write_rows_unlocked(rows)
            return dict(entry)

    def update_action_outcome(
        self,
        *,
        action_id: str,
        status: str,
        outcome: str = "",
        outline: str | None = None,
        queued_receipt: str | None = None,
        updated_by_chat: str | None = None,
        timestamp: float | None = None,
    ) -> dict[str, Any] | None:
        """Atomically link a terminal outcome onto an existing `self_action` entry by `action_id`,
        bumping its `seq` so downstream chats observe the state transition on one single record."""
        clean_action_id = str(action_id or "").strip()
        if not clean_action_id:
            return None
        clean_status = str(status or "completed").strip()
        if clean_status not in _VALID_ACTION_STATUSES:
            clean_status = "completed"
        clean_outcome = _normalize_text(outcome, MAX_ENTRY_TEXT_CHARS) if outcome else ""
        clean_outline = _normalize_text(outline, 240) if outline else ""
        clean_queued = _normalize_text(queued_receipt, 200) if queued_receipt else ""
        clean_updater = str(updated_by_chat or "").strip()
        ts = float(self.clock() if timestamp is None else timestamp)

        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self._lock_path):
            rows = self._read_entries_unlocked()
            target_idx = -1
            for idx, prev in enumerate(rows):
                if prev.get("kind") == "self_action" and prev.get("action_id") == clean_action_id:
                    target_idx = idx
                    break
            if target_idx < 0:
                return None
            next_seq = (int(rows[-1]["seq"]) + 1) if rows else 1
            updated = dict(rows.pop(target_idx))
            updated["seq"] = next_seq
            updated["time"] = ts
            updated["updated_at"] = ts
            updated["status"] = clean_status
            if clean_queued:
                updated["queued_receipt"] = clean_queued
            if clean_outline:
                updated["outline"] = clean_outline
            if clean_outcome:
                updated["outcome"] = clean_outcome
                updated["text"] = clean_outcome
            if clean_updater:
                updated["updated_by_chat"] = clean_updater
            rows.append(updated)
            self._write_rows_unlocked(rows)
            return dict(updated)

    def append(
        self,
        *,
        chat: str,
        place: str,
        trust: str,
        speaker: str,
        speaker_role: str,
        text: str,
        public_digest: str | None = None,
        action_summary: str | None = None,
        timestamp: float | None = None,
        source_id: str | None = None,
        visibility: str | None = None,
        outline: str | None = None,
        sealed_payload: str | None = None,
    ) -> dict[str, Any] | None:
        """Scrub secrets, dedupe, and atomically append one entry to `experience.jsonl`."""
        clean_text = _normalize_text(text, MAX_ENTRY_TEXT_CHARS)
        if not clean_text:
            return None
        clean_trust = str(trust or "private_owner").strip()
        if clean_trust not in _VALID_TRUSTS:
            clean_trust = "private_owner"
        clean_vis = str(visibility or "").strip().lower()
        if clean_vis not in _VALID_VISIBILITIES:
            clean_vis = "private" if clean_trust == "private_owner" else "shared"
        clean_role = str(speaker_role or "self").strip()
        if clean_role not in _VALID_ROLES:
            clean_role = "self"
        clean_chat = str(chat or "main").strip() or "main"
        if self._restricted_chat and self._restricted_chat(clean_chat):
            clean_vis = "private"
        clean_place = str(place or clean_chat).strip() or clean_chat
        clean_speaker = str(speaker or clean_role).strip() or clean_role
        clean_action = _normalize_text(action_summary, MAX_ACTION_SUMMARY_CHARS) if action_summary else ""
        clean_outline = _normalize_text(outline, 240) if outline else ""
        clean_sealed = _normalize_text(sealed_payload, MAX_ENTRY_TEXT_CHARS) if sealed_payload else ""
        # Never allow verbatim private_owner text into `public_digest`.
        if clean_trust == "private_owner" or not public_digest:
            clean_digest = _neutral_public_digest(
                place=clean_place,
                trust=clean_trust,
                speaker=clean_speaker,
                speaker_role=clean_role,
            )
        else:
            clean_digest = _normalize_text(public_digest, 120)
        ts = float(self.clock() if timestamp is None else timestamp)
        text_hash = sha256(clean_text)[:16]
        clean_source_id = str(source_id).strip() if source_id else ""

        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self._lock_path):
            rows = self._read_entries_unlocked()
            # Guard against double-recording the same message within a short window or same source_id
            # across all retained entries (so upgrade backfills cleanly dedupe against existing rows).
            for prev in reversed(rows):
                if clean_source_id and prev.get("source_id") == clean_source_id and prev.get("chat") == clean_chat:
                    return dict(prev)
                if (
                    prev.get("kind") != "self_action"
                    and prev.get("chat") == clean_chat
                    and prev.get("speaker") == clean_speaker
                    and prev.get("text_hash") == text_hash
                    and abs(ts - float(prev.get("time") or 0.0)) <= self.dedupe_window_seconds
                ):
                    return dict(prev)
            next_seq = (int(rows[-1]["seq"]) + 1) if rows else 1
            role_prov = {"self": "own", "owner": "owner", "peer": "peer", "external": "external"}.get(clean_role, "external")
            entry: dict[str, Any] = {
                "seq": next_seq,
                "time": ts,
                "chat": clean_chat,
                "place": clean_place,
                "trust": clean_trust,
                "visibility": clean_vis,
                "speaker": clean_speaker,
                "speaker_role": clean_role,
                "provenance": role_prov,
                "text": clean_text,
                "public_digest": clean_digest,
                "text_hash": text_hash,
            }
            if clean_action:
                entry["action_summary"] = clean_action
            if clean_outline:
                entry["outline"] = clean_outline
            if clean_sealed:
                entry["sealed_payload"] = clean_sealed
            if clean_source_id:
                entry["source_id"] = clean_source_id
            rows.append(entry)
            self._write_rows_unlocked(rows)
            return dict(entry)

    def _render_rollup(self, older: list[dict[str, Any]], max_chars: int) -> str:
        """Deterministically roll up overflow entries while preserving distinct
        `[speaker @ place | trust]` provenance buckets (never flattening peer/external into owner)."""
        if not older or max_chars <= 0:
            return ""
        buckets: dict[str, dict[str, Any]] = {}
        for row in older:
            prov = _entry_provenance_label(row)
            bucket = buckets.get(prov)
            if bucket is None:
                bucket = {"prov": prov, "count": 0, "latest_text": ""}
                buckets[prov] = bucket
            bucket["count"] += 1
            bucket["latest_text"] = str(row.get("text") or "").strip()

        lines = [f"Earlier cross-place rollup ({len(older)} entries; provenance preserved):"]
        for bucket in buckets.values():
            snippet = bucket["latest_text"]
            if len(snippet) > 72:
                snippet = snippet[:71].rstrip() + "…"
            cnt = bucket["count"]
            noun = "entry" if cnt == 1 else "entries"
            line = f"- [{bucket['prov']}] ({cnt} {noun}; latest: {snippet})"
            candidate = "\n".join(lines + [line])
            if len(candidate) <= max_chars:
                lines.append(line)
            else:
                compact_line = f"- [{bucket['prov']}] ({cnt} {noun})"
                if len("\n".join(lines + [compact_line])) <= max_chars:
                    lines.append(compact_line)
        result = "\n".join(lines)
        if len(result) > max_chars:
            result = result[: max(1, max_chars - 1)].rstrip() + "…"
        return result

    def _render_external_projection(
        self,
        cross: list[dict[str, Any]],
        max_chars: int,
    ) -> str:
        """Projection B ("Going Out Without Carrying the Diary"): sanitized high-level
        activity only, never verbatim `private_owner` text, strictly bounded."""
        budget = min(max(120, int(max_chars or MAX_EXTERNAL_PROJECTION_CHARS)), MAX_EXTERNAL_PROJECTION_CHARS)
        # Collapse consecutive identical public_digest values into compact activity lines.
        collapsed: list[dict[str, Any]] = []
        for row in cross:
            digest = str(row.get("public_digest") or "").strip()
            if not digest:
                digest = _neutral_public_digest(
                    place=str(row.get("place") or "main"),
                    trust=str(row.get("trust") or "private_owner"),
                    speaker=str(row.get("speaker") or "self"),
                    speaker_role=str(row.get("speaker_role") or "self"),
                )
            digest = _normalize_text(digest, 120)
            ts = _format_clock(row.get("time"))
            if collapsed and collapsed[-1]["digest"] == digest:
                collapsed[-1]["count"] += 1
                collapsed[-1]["ts"] = ts
            else:
                collapsed.append({"ts": ts, "digest": digest, "count": 1})

        # Pack most recent activity lines within budget.
        selected: list[str] = []
        used = len(_PROJECTION_B_HEADER) + 1
        for item in reversed(collapsed):
            suffix = f" (x{item['count']})" if item["count"] > 1 else ""
            line = f"- [{item['ts']}] {item['digest']}{suffix}"
            if used + len(line) + 1 > budget:
                if not selected:
                    avail = max(16, budget - used - 1)
                    selected.append(line[: max(1, avail - 1)].rstrip() + "…")
                break
            selected.append(line)
            used += len(line) + 1
        selected.reverse()
        if not selected:
            return ""
        out = "\n".join([_PROJECTION_B_HEADER, *selected])
        if len(out) > budget:
            out = out[: max(1, budget - 1)].rstrip() + "…"
        return out

    def _render_self_actions_section(
        self,
        actions: list[dict[str, Any]],
        *,
        max_entries: int,
        max_chars: int,
        target_trust: str = "private_owner",
    ) -> str:
        """Render host-verified `self_action` entries under 2nd-person framing within budget."""
        if not actions or max_chars <= 0:
            return ""
        budget = max(160, int(max_chars))
        cap = max(1, int(max_entries))
        formatted = [
            ln
            for ln in (_format_self_action_line(r, target_trust=target_trust) for r in actions)
            if ln
        ]
        if not formatted:
            return ""
        if len(actions) <= cap:
            candidate = "\n".join([_SELF_ACTION_LEDGER_HEADER, *formatted])
            if len(candidate) <= budget:
                return candidate
        header_len = len(_SELF_ACTION_LEDGER_HEADER) + 1
        avail = max(80, budget - header_len)
        selected: list[str] = []
        used = 0
        for line in reversed(formatted[-cap:]):
            add_len = len(line) + (1 if selected else 0)
            if used + add_len > avail and selected:
                break
            if used + add_len > avail:
                clipped = line[: max(1, avail - 1)].rstrip() + "…"
                selected.append(clipped)
                used += len(clipped)
                break
            selected.append(line)
            used += add_len
        selected.reverse()
        out = "\n".join([_SELF_ACTION_LEDGER_HEADER, *selected])
        return out[: max(1, budget - 1)].rstrip() + "…" if len(out) > budget else out

    def _render_dialogue_section(
        self,
        dialogue: list[dict[str, Any]],
        *,
        max_entries: int,
        max_chars: int,
        target_trust: str = "private_owner",
    ) -> str:
        """Render cross-place dialogue entries under Projection A with provenance-preserving rollup."""
        if not dialogue or max_chars <= 0:
            return ""
        budget = max(240, int(max_chars))
        entry_cap = max(1, int(max_entries))
        formatted_all = [_format_entry_line(r, target_trust=target_trust) for r in dialogue]

        # Fast path: everything fits verbatim within both entry_cap and budget.
        if len(dialogue) <= entry_cap:
            candidate = "\n".join([_PROJECTION_A_HEADER, *formatted_all])
            if len(candidate) <= budget:
                return candidate

        # Overflow path: keep most recent entries verbatim + deterministic provenance-preserving rollup.
        max_recent = min(len(dialogue), entry_cap)
        header_len = len(_PROJECTION_A_HEADER) + 1
        rollup_reserve = min(max(260, int((budget - header_len) * 0.45)), max(260, budget - header_len - 140))
        recent_budget = max(120, budget - header_len - rollup_reserve - 1)

        recent_lines: list[str] = []
        recent_used = 0
        for line in reversed(formatted_all[-max_recent:]):
            add_len = len(line) + (1 if recent_lines else 0)
            if recent_used + add_len > recent_budget and recent_lines:
                break
            if recent_used + add_len > recent_budget:
                clipped = line[: max(1, recent_budget - 1)].rstrip() + "…"
                recent_lines.append(clipped)
                recent_used += len(clipped)
                break
            recent_lines.append(line)
            recent_used += add_len
        recent_lines.reverse()

        older_count = len(dialogue) - len(recent_lines)
        if older_count <= 0:
            out = "\n".join([_PROJECTION_A_HEADER, *recent_lines])
            return out[: max(1, budget - 1)].rstrip() + "…" if len(out) > budget else out

        remaining_for_rollup = max(80, budget - header_len - len("\n".join(recent_lines)) - 2)
        rollup = self._render_rollup(dialogue[:older_count], max_chars=remaining_for_rollup)
        parts = [_PROJECTION_A_HEADER]
        if rollup:
            parts.append(rollup)
        parts.extend(recent_lines)
        out = "\n".join(parts)
        return out[: max(1, budget - 1)].rstrip() + "…" if len(out) > budget else out

    def _read_curated_unlocked(self) -> list[dict[str, Any]]:
        if not self.curated_path.exists():
            return []
        try:
            raw = atomic_read_text(self.curated_path)
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("id") and row.get("visibility") in _VALID_VISIBILITIES:
                out.append(row)
        return out

    def _write_curated_unlocked(self, rows: list[dict[str, Any]]) -> None:
        rows = rows[-120:]
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else "")
        atomic_write(self.curated_path, body, private=True)

    def curated_summaries(self, *, visibility: str | None = None) -> list[dict[str, Any]]:
        """Read persisted curated cross-place experience summaries (optionally filtered by visibility)."""
        if not self.curated_path.exists():
            rows: list[dict[str, Any]] = []
        elif not self._lock_path.exists():
            rows = list(self._read_curated_unlocked())
        else:
            with file_lock(self._lock_path):
                rows = list(self._read_curated_unlocked())
        if visibility in _VALID_VISIBILITIES:
            return [r for r in rows if r.get("visibility") == visibility]
        return rows

    @staticmethod
    def _summarize_source_rows(rows: list[dict[str, Any]], max_chars: int = 400, *, shared_only: bool = False) -> str:
        """Build a concise, deterministic, provenance-preserving summary over a same-visibility batch.

        When `shared_only=True` (Unified Self v4 hard isolation), reads STRICTLY `outline` (or
        public `text`/`outcome` of non-private unsealed rows) and NEVER touches `sealed_payload`
        or raw private chat transcripts."""
        pieces: list[str] = []
        for r in rows:
            if shared_only:
                clean_outline = _normalize_text(str(r.get("outline") or ""), 120)
                is_priv = _entry_visibility(r) == "private" or str(r.get("trust") or "") == "private_owner"
                if clean_outline:
                    # For private-origin rows with clean-side approved outline, omit private place labels.
                    label = "self" if is_priv else _entry_provenance_label(r)
                    pieces.append(f"[{label}] {clean_outline}")
                    continue
                if is_priv or bool(r.get("sealed_payload")):
                    continue
                prov = _entry_provenance_label(r)
                txt = _normalize_text(str(r.get("text") or r.get("outcome") or ""), 120)
                if txt:
                    pieces.append(f"[{prov}] {txt}")
                continue
            prov = _entry_provenance_label(r)
            txt = _normalize_text(str(r.get("text") or r.get("outcome") or ""), 120)
            if txt:
                pieces.append(f"[{prov}] {txt}")
        joined = "; ".join(pieces)
        if len(joined) <= max_chars:
            return joined
        return joined[: max(1, max_chars - 1)].rstrip() + "…"

    def write_curated_summary(
        self,
        sources: list[dict[str, Any]] | list[int],
        *,
        summary_private: str | None = None,
        summary_shared: str | None = None,
        expected_epoch: int | None = None,
        batch_id: str | None = None,
        timestamp: float | None = None,
    ) -> dict[str, Any]:
        """Persist curated cross-place experience summary record(s) anchored to on-disk
        `source_event_seqs`, enforcing I8 mixed-source visibility splitting and I7 epoch CAS.

        If `sources` mixes `private_owner`/`visibility='private'` rows with shared-room rows,
        ALWAYS emits two separate records (`visibility='private'` citing only private seqs, and
        `visibility='shared'` citing only shared seqs) so private text NEVER enters shared rooms."""
        if not sources:
            raise ValueError("curated summary requires at least one source event")
        requested_seqs: list[int] = []
        for item in sources:
            if isinstance(item, int):
                requested_seqs.append(item)
            elif isinstance(item, dict) and isinstance(item.get("seq"), int):
                requested_seqs.append(int(item["seq"]))
            else:
                raise ValueError("curated summary sources must be persisted experience entries or integer seqs")
        self.directory.mkdir(parents=True, exist_ok=True)
        ts = float(self.clock() if timestamp is None else timestamp)
        with file_lock(self._lock_path):
            cur_epoch = int(self._read_meta_unlocked()["epoch"])
            if expected_epoch is not None and cur_epoch != int(expected_epoch):
                return {
                    "ok": False,
                    "status": "discarded_stale_epoch",
                    "expected_epoch": int(expected_epoch),
                    "current_epoch": cur_epoch,
                    "written": [],
                }
            on_disk = {int(r["seq"]): r for r in self._read_entries_unlocked()}
            missing = [s for s in requested_seqs if s not in on_disk]
            if missing:
                raise ValueError(f"unanchored source_event_seqs not found on disk: {missing}")
            resolved = [on_disk[s] for s in dict.fromkeys(requested_seqs)]
            private_rows = [
                r for r in resolved
                if _entry_visibility(r) == "private" or str(r.get("trust") or "") == "private_owner"
            ]
            shared_rows = [
                r for r in resolved
                if not (_entry_visibility(r) == "private" or str(r.get("trust") or "") == "private_owner")
                or bool(str(r.get("outline") or "").strip())
            ]
            existing = self._read_curated_unlocked()
            written: list[dict[str, Any]] = []
            for vis, bucket, custom_text in (
                ("private", private_rows, summary_private),
                ("shared", shared_rows, summary_shared),
            ):
                if not bucket:
                    continue
                seqs = [int(r["seq"]) for r in bucket]
                if vis == "shared":
                    places = sorted({
                        str(r.get("place") or "")
                        for r in bucket
                        if r.get("place") and str(r.get("trust") or "") != "private_owner"
                    })
                    auto_text = self._summarize_source_rows(bucket, shared_only=True)
                else:
                    places = sorted({str(r.get("place") or "") for r in bucket if r.get("place")})
                    auto_text = self._summarize_source_rows(bucket, shared_only=False)
                text = _normalize_text(
                    custom_text if (custom_text and str(custom_text).strip()) else auto_text,
                    600,
                )
                if not text:
                    continue
                dedupe_key = sha256(f"{vis}|{seqs}")[:12]
                rec_id = f"cur-{dedupe_key}"
                if any(r.get("id") == rec_id for r in existing):
                    continue
                rec: dict[str, Any] = {
                    "id": rec_id,
                    "time": ts,
                    "visibility": vis,
                    "source_event_seqs": seqs,
                    "places": places,
                    "text": text,
                    "epoch": cur_epoch,
                }
                if batch_id:
                    rec["batch_id"] = str(batch_id)
                existing.append(rec)
                written.append(dict(rec))
            if written:
                self._write_curated_unlocked(existing)
            return {
                "ok": True,
                "status": "committed",
                "epoch": cur_epoch,
                "split": bool(private_rows and shared_rows),
                "written": written,
            }

    @staticmethod
    def _canonical_curated_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(row, dict):
            return None
        return {
            "id": str(row.get("id") or ""),
            "visibility": str(row.get("visibility") or ""),
            "source_event_seqs": [int(s) for s in (row.get("source_event_seqs") or ()) if isinstance(s, int)],
            "places": sorted(str(p) for p in (row.get("places") or ()) if p),
            "text": str(row.get("text") or ""),
            "batch_id": str(row.get("batch_id") or ""),
            "epoch": int(row.get("epoch") or 0),
        }

    def rollback_curated_entry(
        self,
        entry_id: str,
        *,
        before: dict[str, Any] | None,
        expected_after: dict[str, Any] | None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Surgically restore or remove ONE curated experience record by `id` (I6 / G4a / G4b).

        - Checks live on-disk row against `expected_after`; if diverged and `force=False`, returns
          `conflict=True` without mutating any other entry.
        - Never touches unrelated curated entries (preserving subsequent additions).
        - Performs atomic write + read-back verification."""
        target_id = str(entry_id or "").strip()
        if not target_id:
            return {"ok": False, "conflict": False, "reason": "missing_entry_id"}
        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self._lock_path):
            rows = self._read_curated_unlocked()
            idx = next((i for i, r in enumerate(rows) if str(r.get("id") or "") == target_id), None)
            live = dict(rows[idx]) if idx is not None else None
            if not force and self._canonical_curated_row(live) != self._canonical_curated_row(expected_after):
                return {
                    "ok": False,
                    "conflict": True,
                    "reason": "modified_after_batch",
                    "expected_after": dict(expected_after) if isinstance(expected_after, dict) else None,
                    "current": live,
                }
            if before is None:
                new_rows = [r for r in rows if str(r.get("id") or "") != target_id]
            else:
                restored = dict(before)
                if idx is not None:
                    new_rows = list(rows)
                    new_rows[idx] = restored
                else:
                    new_rows = [*rows, restored]
            self._write_curated_unlocked(new_rows)
            verified = self._read_curated_unlocked()
            landed = next((r for r in verified if str(r.get("id") or "") == target_id), None)
            if self._canonical_curated_row(landed) != self._canonical_curated_row(before):
                return {
                    "ok": False,
                    "conflict": False,
                    "reason": "readback_mismatch",
                    "current": landed,
                }
            return {"ok": True, "conflict": False, "restored": dict(landed) if landed is not None else None}

    def render_curated_summaries(
        self,
        *,
        target_trust: str,
        max_entries: int = 4,
        max_chars: int = 900,
    ) -> str:
        """Render visibility-gated curated cross-place summaries (I8 Exposure Gate)."""
        trust = str(target_trust or "external_shared").strip()
        if trust == "external_shared":
            return ""
        summaries = self.curated_summaries()
        if not summaries:
            return ""
        if trust == "local_commons":
            summaries = [s for s in summaries if s.get("visibility") == "shared"]
        if not summaries:
            return ""
        budget = max(160, int(max_chars or 900))
        cap = max(1, int(max_entries or 4))
        per_entry_limit = (
            MAX_RENDERED_CURATED_SHARED_CHARS
            if trust == "local_commons"
            else MAX_RENDERED_CURATED_PRIVATE_CHARS
        )
        lines: list[str] = []
        used = len(_CURATED_EXPERIENCE_HEADER) + 1
        for rec in reversed(summaries[-cap:]):
            ts = _format_clock(rec.get("time"))
            vis = str(rec.get("visibility") or "shared")
            seqs = rec.get("source_event_seqs") or []
            seq_tag = f"seqs={seqs[0]}..{seqs[-1]}" if len(seqs) > 1 else (f"seq={seqs[0]}" if seqs else "")
            text = _normalize_text(str(rec.get("text") or ""), per_entry_limit)
            line = f"- [{ts} | {vis}" + (f" | {seq_tag}" if seq_tag else "") + f"] {text}"
            add = len(line) + (1 if lines else 0)
            if used + add > budget and lines:
                break
            lines.append(line)
            used += add
        if not lines:
            return ""
        lines.reverse()
        out = "\n".join([_CURATED_EXPERIENCE_HEADER, *lines])
        return out[: max(1, budget - 1)].rstrip() + "…" if len(out) > budget else out

    def render_room_recent_workspace_timeline(
        self,
        *,
        room: str,
        max_entries: int = 6,
        max_chars: int = 900,
    ) -> str:
        """Render a bounded, multi-turn persistent first-person timeline of sanitized,
        non-confidential completed workspace actions relevant to local Commons `#room`.

        L4 Hard Invariants:
        - NEVER reads `sealed_payload` (zero `sealed_payload_read_probe()` invocations).
        - Excludes all `visibility == 'private'` and unapproved private deliberate actions.
        - Strictly scopes room-bound workspace updates to `room` (zero cross-room leak).
        - Independent of `last_experience_seq` so completed workspace work stays visible
          across multiple subsequent room turns and host restarts."""
        clean_room = str(room or "").strip().lstrip("#").lower()
        if not clean_room:
            return ""
        rows = self.entries()
        if not rows:
            return ""
        candidates: list[str] = []
        for row in rows:
            if row.get("kind") != "self_action":
                continue
            if str(row.get("visibility") or "").strip().lower() == "private":
                continue
            if str(row.get("status") or "").strip() != "completed":
                continue
            if not _is_private_origin_action(row):
                continue
            targs = row.get("tool_args") if isinstance(row.get("tool_args"), dict) else {}
            row_room = str(targs.get("room") or "").strip().lstrip("#").lower()
            if not row_room:
                trig = str(row.get("trigger") or "").strip()
                if trig.startswith("commons.send(#") and trig.endswith(")"):
                    row_room = trig[len("commons.send(#"):-1].strip().lstrip("#").lower()
            is_handoff = _is_commons_handoff_action(row)
            clean_outline = _normalize_text(str(row.get("outline") or ""), 200)
            if is_handoff:
                if row_room != clean_room:
                    continue
                outcome = _normalize_text(str(row.get("outcome") or ""), 140)
                summary = clean_outline or outcome
                if not summary:
                    continue
                ts = _format_clock(row.get("time"))
                dep_tag = f" (from #{clean_room})" if targs.get("has_departure_anchor") else ""
                if outcome and outcome != summary:
                    line = f"- [{ts}] Finished in personal workspace{dep_tag}: {summary} | {outcome}"
                else:
                    line = f"- [{ts}] Finished in personal workspace{dep_tag}: {summary}"
                candidates.append(line)
            else:
                if not clean_outline:
                    continue
                if row_room and row_room != clean_room:
                    continue
                ts = _format_clock(row.get("time"))
                candidates.append(f"- [{ts}] Finished in personal workspace: {clean_outline}")
        if not candidates:
            return ""
        budget = max(180, int(max_chars or 900))
        cap = max(1, int(max_entries or 6))
        selected: list[str] = []
        used = len(_WORKSPACE_TIMELINE_HEADER) + 1
        for line in reversed(candidates[-cap:]):
            add = len(line) + (1 if selected else 0)
            if used + add > budget and selected:
                break
            if used + add > budget:
                avail = max(40, budget - used - 1)
                selected.append(line[: max(1, avail - 1)].rstrip() + "…")
                break
            selected.append(line)
            used += add
        if not selected:
            return ""
        selected.reverse()
        out = "\n".join([_WORKSPACE_TIMELINE_HEADER, *selected])
        return out[: max(1, budget - 1)].rstrip() + "…" if len(out) > budget else out

    def render_for_providers(
        self,
        *,
        for_chat: str,
        target_trust: str,
        providers: set[str] | frozenset[str] | list[str] | tuple[str, ...],
        after_seq: int = 0,
        max_entries: int = 24,
        max_chars: int = 6000,
    ) -> tuple[str, int]:
        """Render experience & action-ledger sections strictly according to active Behavior Tree
        `context_assembly` providers (`action_ledger`, `experience`, `curated_experience_shared`).

        Guarantees byte-for-byte parity with `render_delta()` when matching providers are active,
        and enforces I8 Exposure Gate unconditionally when `target_trust != 'private_owner'`."""
        prov_set = {str(p).strip() for p in (providers or ()) if str(p).strip()}
        include_ledger = "action_ledger" in prov_set
        trust = str(target_trust or "external_shared").strip()
        if trust == "private_owner":
            include_dialogue = "experience" in prov_set or "curated_experience_shared" in prov_set
        else:
            include_dialogue = "curated_experience_shared" in prov_set
        if not include_ledger and not include_dialogue:
            return "", int(after_seq or 0)
        return self._render_delta_core(
            for_chat=for_chat,
            target_trust=trust,
            after_seq=after_seq,
            max_entries=max_entries,
            max_chars=max_chars,
            include_ledger=include_ledger,
            include_dialogue=include_dialogue,
            include_curated=include_dialogue,
        )

    def _render_delta_core(
        self,
        *,
        for_chat: str,
        target_trust: str,
        after_seq: int = 0,
        max_entries: int = 24,
        max_chars: int = 6000,
        include_ledger: bool = True,
        include_dialogue: bool = True,
        include_curated: bool = True,
    ) -> tuple[str, int]:
        cursor = int(after_seq or 0)
        rows = self.entries()
        latest = max(cursor, int(rows[-1]["seq"])) if rows else cursor
        target_chat = str(for_chat or "")
        trust = str(target_trust or "external_shared").strip()
        budget = max(240, int(max_chars or 6000))
        entry_cap = max(1, int(max_entries or 24))
        curated_sec = (
            self.render_curated_summaries(
                target_trust=trust,
                max_entries=3 if trust == "local_commons" else 4,
                max_chars=min(650 if trust == "local_commons" else 900, max(240, budget // 4)),
            )
            if include_curated
            else ""
        )
        if not rows:
            return curated_sec, cursor
        visible = [
            r for r in rows
            if int(r.get("seq") or 0) > cursor
            and _is_visible_to_chat(r, target_chat)
            and _allowed_by_exposure_gate(r, trust)
        ]
        if not visible:
            return curated_sec, latest
        # Preserve exact chronological ordering even when upgrade backfills append older-timestamp
        # entries with newer `seq` numbers.
        visible.sort(key=lambda r: (float(r.get("time") or 0.0), int(r.get("seq") or 0)))

        if trust == "external_shared":
            if not include_dialogue:
                return "", latest
            return self._render_external_projection(visible, max_chars=max_chars), latest

        # Strictly separate host-verified personal action ledger (2nd-person framing) from
        # exposure-gated cross-place dialogue continuity.
        self_actions = (
            [r for r in visible if r.get("kind") in ("self_action", "maintenance")]
            if include_ledger
            else []
        )
        dialogue = (
            [r for r in visible if r.get("kind") not in ("self_action", "maintenance")]
            if include_dialogue
            else []
        )
        dialogue_cap = (
            min(entry_cap, MAX_LOCAL_COMMONS_DIALOGUE_ENTRIES)
            if trust == "local_commons"
            else entry_cap
        )
        dialogue_max_budget = (
            min(budget, MAX_LOCAL_COMMONS_DIALOGUE_CHARS)
            if trust == "local_commons"
            else budget
        )

        body = ""
        if self_actions and not dialogue:
            body = self._render_self_actions_section(
                self_actions, max_entries=entry_cap, max_chars=budget, target_trust=trust
            )
        elif dialogue and not self_actions:
            body = self._render_dialogue_section(
                dialogue,
                max_entries=dialogue_cap,
                max_chars=dialogue_max_budget,
                target_trust=trust,
            )
        elif self_actions and dialogue:
            action_full = self._render_self_actions_section(
                self_actions, max_entries=entry_cap, max_chars=budget, target_trust=trust
            )
            dialogue_full = self._render_dialogue_section(
                dialogue,
                max_entries=dialogue_cap,
                max_chars=dialogue_max_budget,
                target_trust=trust,
            )
            if len(action_full) + 2 + len(dialogue_full) <= budget:
                body = f"{action_full}\n\n{dialogue_full}"
            else:
                action_budget = min(len(action_full), max(240, int(budget * 0.4)))
                dialogue_budget = min(dialogue_max_budget, max(240, budget - action_budget - 2))
                action_sec = self._render_self_actions_section(
                    self_actions, max_entries=max(1, entry_cap // 2), max_chars=action_budget, target_trust=trust
                )
                dialogue_sec = self._render_dialogue_section(
                    dialogue,
                    max_entries=dialogue_cap,
                    max_chars=dialogue_budget,
                    target_trust=trust,
                )
                body = "\n\n".join(p for p in (action_sec, dialogue_sec) if p)

        parts = [p for p in (body, curated_sec) if p]
        out = "\n\n".join(parts)
        if len(out) > budget:
            out = out[: max(1, budget - 1)].rstrip() + "…"
        return out, latest

    def render_delta(
        self,
        *,
        for_chat: str,
        target_trust: str,
        after_seq: int = 0,
        max_entries: int = 24,
        max_chars: int = 6000,
    ) -> tuple[str, int]:
        """Render unseen personal action ledger & exposure-gated cross-place experience entries
        since `after_seq` for `for_chat`.

        Returns `(rendered_block, latest_seq)`. Never duplicates dialogue originating in `for_chat`
        and never leaks `private_owner`/`visibility='private'` dialogue into shared rooms (I8)."""
        return self._render_delta_core(
            for_chat=for_chat,
            target_trust=target_trust,
            after_seq=after_seq,
            max_entries=max_entries,
            max_chars=max_chars,
            include_ledger=True,
            include_dialogue=True,
            include_curated=True,
        )
