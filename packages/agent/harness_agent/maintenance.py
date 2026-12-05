"""Orthogonal self-maintenance engine and L4 same-tick arbitration (v2.1 Spec).

Implements:
- Single-tick L4 arbitration (`arbitrate_tick`) enforcing `safety > dispatch > self_maintenance`,
  zero owner-latency blocking, shared read-only snapshot isolation, and deterministic commit
  order (`builtin.compact_context -> builtin.curate_experience -> builtin.update_memory ->
  builtin.evolve_tree`).
- Four orthogonal builtin atomic maintenance skills with independent non-maintenance high-water
  cursors (`last_source_seq`), atomic cursor+artifact commits, `source_event_id` idempotent
  deduplication (G9), `ExperienceStream` epoch CAS (I7/G5), L4 red-line immunity (I2/G6),
  waking-priority conflict marking (I1/G6), write read-back + capacity verification (I5/G10),
  compaction debounce circuit-breaker (G12), and isomorphic action ledger attribution
  (`kind="maintenance"`, `trigger_initiator="own"`, `trigger_channel_trust="private_owner"`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any

from harness.sdk import atomic_read_text, atomic_write, file_lock, sha256
from .chats import MAIN
from .experience import classify_action_signal

_LOG = logging.getLogger(__name__)

DEFAULT_ADOPTION_THRESHOLD = 3
HABIT_STAGES: tuple[str, ...] = ("proposed", "shadow", "active")

MAINTENANCE_SKILLS: tuple[str, ...] = (
    "builtin.compact_context",
    "builtin.curate_experience",
    "builtin.update_memory",
    "builtin.evolve_tree",
)
_MAINTENANCE_ORDER: dict[str, int] = {name: idx for idx, name in enumerate(MAINTENANCE_SKILLS)}

# L4 Red-Line targets strictly immune to offline maintenance mutations (I2).
PROTECTED_REDLINE_TARGETS: frozenset[str] = frozenset({
    "soul.md",
    "user.md",
    "soul",
    "user",
    "owner_norm",
    "owner_norms",
})

_COMPACT_MIN_GAIN = 0.05
_COMPACT_THRESHOLD = 0.70
_COMPACT_BASE_BACKOFF_SECONDS = 60.0
_COMPACT_MAX_BACKOFF_SECONDS = 1800.0
_COMPACT_CONTENTION_BASE_BACKOFF = 2.0
_COMPACT_CONTENTION_MAX_BACKOFF = 30.0


def _derive_proposed_action(cand: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Derive a deterministic host-matchable action descriptor from a shadow habit candidate."""
    explicit = cand.get("proposed_action")
    if isinstance(explicit, dict) and explicit:
        out: dict[str, Any] = {}
        for k in ("skill", "tool", "verb", "branch"):
            v = str(explicit.get(k) or "").strip()
            if v:
                out[k] = v
        if isinstance(explicit.get("match"), dict) and explicit["match"]:
            out["match"] = dict(explicit["match"])
        if out:
            return out
    do = spec.get("do") if isinstance(spec.get("do"), dict) else {}
    if isinstance(do.get("skill"), str) and do["skill"].strip():
        return {"skill": do["skill"].strip()}
    if isinstance(do.get("inject"), dict):
        skills = [str(s).strip() for s in (do["inject"].get("skills") or ()) if str(s).strip()]
        if skills:
            return {"skill": skills[0]}
    when = spec.get("when") if isinstance(spec.get("when"), dict) else {}
    if isinstance(when.get("action"), str) and when["action"].strip():
        return {"verb": when["action"].strip()}
    return {}


def _extract_host_tool_tokens(action_row: dict[str, Any]) -> set[str]:
    """Extract exact host-recorded tool/verb/skill tokens from a persisted `self_action` row
    (never from free-form model prose)."""
    tokens: set[str] = set()
    skill = str(action_row.get("skill") or "").strip()
    if skill:
        tokens.add(skill)
    te = action_row.get("trigger_event") if isinstance(action_row.get("trigger_event"), dict) else {}
    for k in ("verb", "skill", "tool"):
        v = str(te.get(k) or "").strip()
        if v:
            tokens.add(v)
    summary = str(action_row.get("action_summary") or "").strip()
    if summary.startswith("tools:"):
        raw_list = summary[len("tools:"):].strip()
        if "(+" in raw_list:
            raw_list = raw_list.split("(+", 1)[0]
        for part in raw_list.split(","):
            tok = part.strip()
            if tok:
                tokens.add(tok)
    return tokens


def _action_matches_candidate(action_row: dict[str, Any], cand: dict[str, Any]) -> tuple[bool, str]:
    """Match a host-verified persisted `self_action` against a shadow habit's `proposed_action` (I4/G2).
    Never inspects verbal dialogue prose."""
    if not isinstance(action_row, dict) or not isinstance(cand, dict):
        return False, ""
    if action_row.get("kind") != "self_action" or action_row.get("actor") != "self":
        return False, ""
    if action_row.get("status") != "completed":
        return False, ""
    pa = cand.get("proposed_action")
    if not isinstance(pa, dict) or not pa:
        pa = _derive_proposed_action(cand, cand.get("spec") if isinstance(cand.get("spec"), dict) else {})
    if not pa:
        return False, ""
    tokens = _extract_host_tool_tokens(action_row)
    matched_parts: list[str] = []
    if pa.get("skill"):
        want_skill = str(pa["skill"]).strip()
        if want_skill not in tokens:
            return False, ""
        matched_parts.append(f"skill={want_skill}")
    for key in ("tool", "verb"):
        if pa.get(key):
            want_tok = str(pa[key]).strip()
            if want_tok not in tokens:
                return False, ""
            matched_parts.append(f"{key}={want_tok}")
    if pa.get("branch"):
        want_branch = str(pa["branch"]).strip()
        if str(action_row.get("branch") or "").strip() != want_branch:
            return False, ""
        matched_parts.append(f"branch={want_branch}")
    if isinstance(pa.get("match"), dict) and pa["match"]:
        tool_args = action_row.get("tool_args") if isinstance(action_row.get("tool_args"), dict) else {}
        trig_ev = action_row.get("trigger_event") if isinstance(action_row.get("trigger_event"), dict) else {}
        for mk, mv in pa["match"].items():
            actual = tool_args.get(mk, trig_ev.get(mk))
            if actual != mv:
                return False, ""
        matched_parts.append("match")
    if not matched_parts:
        return False, ""
    return True, ",".join(matched_parts)


def _resolve_verified_action_row(
    entries: list[dict[str, Any]],
    *,
    action_id: str | None = None,
    action_seq: int | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Strictly resolve an on-disk `ExperienceStream` row by `action_id` and/or `action_seq` (A3).

    When BOTH `action_id` and `action_seq` are supplied, they MUST identify the exact same
    on-disk row; any mismatch fails closed with `reason='action_identity_mismatch'`."""
    want_aid = str(action_id or "").strip()
    want_seq: int | None = None
    if action_seq is not None and not isinstance(action_seq, bool):
        try:
            want_seq = int(action_seq)
        except (TypeError, ValueError):
            return None, "unverified_action"
    if not want_aid and want_seq is None:
        return None, "unverified_action"

    by_aid: dict[str, dict[str, Any]] = {}
    by_seq: dict[int, dict[str, Any]] = {}
    for row in entries:
        if not isinstance(row, dict):
            continue
        aid = str(row.get("action_id") or "").strip()
        if aid:
            by_aid[aid] = row
        if isinstance(row.get("seq"), int):
            by_seq[int(row["seq"])] = row

    if want_aid and want_seq is not None:
        row_seq = by_seq.get(want_seq)
        row_aid = by_aid.get(want_aid)
        if row_seq is None or row_aid is None or row_seq is not row_aid:
            return None, "action_identity_mismatch"
        return row_seq, None
    if want_aid:
        row = by_aid.get(want_aid)
        return (row, None) if row is not None else (None, "unverified_action")
    row = by_seq.get(want_seq) if want_seq is not None else None
    return (row, None) if row is not None else (None, "unverified_action")


def _derive_provenance_audience(
    entries: list[dict[str, Any]],
    source_event_seqs: list[int] | tuple[int, ...],
) -> tuple[str, str]:
    """Derive fail-closed `(visibility, source_room)` for a promoted habit's first-fire provenance (A4).

    Defaults to `('private', '')`. Returns `('shared', room)` ONLY if `source_event_seqs` is
    non-empty, every cited seq exists on disk with `visibility == 'shared'` and
    `trust != 'private_owner'`, AND all cited rows belong to the exact same `#room`."""
    seqs = [int(s) for s in (source_event_seqs or ()) if isinstance(s, int) and s > 0]
    if not seqs:
        return "private", ""
    by_seq = {int(r["seq"]): r for r in entries if isinstance(r, dict) and isinstance(r.get("seq"), int)}
    rooms: set[str] = set()
    for s in seqs:
        row = by_seq.get(s)
        if row is None:
            return "private", ""
        if str(row.get("visibility") or "").strip().lower() != "shared":
            return "private", ""
        if str(row.get("trust") or "").strip() == "private_owner":
            return "private", ""
        place = str(row.get("place") or "").strip()
        if not place.startswith("#") or len(place) <= 1:
            return "private", ""
        rooms.add(place[1:])
    if len(rooms) != 1:
        return "private", ""
    return "shared", next(iter(rooms))


def classify_tick_plane(item: dict[str, Any]) -> str:
    """Classify a `TickResult.taken` item into its root plane (`safety`, `dispatch`,
    `self_maintenance`, or `other`) from its active path."""
    path = item.get("path")
    if isinstance(path, (list, tuple)) and len(path) >= 2:
        plane = str(path[1] or "").strip()
        if plane in ("safety", "dispatch", "self_maintenance", "context_assembly"):
            return plane
    ans = item.get("answer") if isinstance(item.get("answer"), dict) else {}
    if "skill" in ans and str(ans["skill"]) in _MAINTENANCE_ORDER:
        return "self_maintenance"
    if "stop" in ans or ans.get("notify") in ("approval", "limit", "login"):
        return "safety"
    return "dispatch"


@dataclass
class ArbitrationDecision:
    """Deterministic L4 same-tick arbitration result (`safety > dispatch > self_maintenance`)."""
    selected: list[dict[str, Any]] = field(default_factory=list)
    preempted_maintenance: list[dict[str, Any]] = field(default_factory=list)
    safety_fired: bool = False
    safety_halted: bool = False
    dispatch_fired: bool = False
    maintenance_only: bool = False


def arbitrate_tick(taken_items: list[dict[str, Any]] | tuple[dict[str, Any], ...]) -> ArbitrationDecision:
    """Enforce L4 same-tick precedence `safety > dispatch > self_maintenance` before any side effect.

    - If any `safety` node fires `stop`, BOTH `dispatch` and `self_maintenance` are preempted.
    - If any `safety` or `dispatch` node fires, `self_maintenance` is preempted (zero maintenance
      writes, zero blocking of owner latency).
    - When only `self_maintenance` items fire, they are ordered deterministically:
      `builtin.compact_context -> builtin.curate_experience -> builtin.update_memory -> builtin.evolve_tree`.
    """
    safety_items: list[dict[str, Any]] = []
    dispatch_items: list[dict[str, Any]] = []
    maint_items: list[dict[str, Any]] = []
    for item in (taken_items or ()):
        if not isinstance(item, dict):
            continue
        plane = classify_tick_plane(item)
        if plane == "safety":
            safety_items.append(item)
        elif plane == "self_maintenance":
            maint_items.append(item)
        else:
            dispatch_items.append(item)

    maint_items.sort(
        key=lambda it: _MAINTENANCE_ORDER.get(
            str((it.get("answer") or {}).get("skill") or ""), 99
        )
    )
    safety_halted = any(
        isinstance(it.get("answer"), dict) and "stop" in it["answer"]
        for it in safety_items
    )
    if safety_halted:
        return ArbitrationDecision(
            selected=safety_items,
            preempted_maintenance=maint_items,
            safety_fired=True,
            safety_halted=True,
            dispatch_fired=bool(dispatch_items),
            maintenance_only=False,
        )
    if safety_items or dispatch_items:
        return ArbitrationDecision(
            selected=[*safety_items, *dispatch_items],
            preempted_maintenance=maint_items,
            safety_fired=bool(safety_items),
            safety_halted=False,
            dispatch_fired=bool(dispatch_items),
            maintenance_only=False,
        )
    return ArbitrationDecision(
        selected=maint_items,
        preempted_maintenance=[],
        safety_fired=False,
        safety_halted=False,
        dispatch_fired=False,
        maintenance_only=bool(maint_items),
    )


def _default_compaction_slot() -> dict[str, Any]:
    return {
        "last_attempt_at": 0.0,
        "backoff_until": 0.0,
        "consecutive_no_gain": 0,
        "consecutive_contention": 0,
        "last_discard_reason": "",
        "last_fill_ratio": 0.0,
    }


def _normalize_compaction_slot(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    return {
        "last_attempt_at": float(src.get("last_attempt_at") or 0.0),
        "backoff_until": float(src.get("backoff_until") or 0.0),
        "consecutive_no_gain": int(src.get("consecutive_no_gain") or 0),
        "consecutive_contention": int(src.get("consecutive_contention") or 0),
        "last_discard_reason": str(src.get("last_discard_reason") or ""),
        "last_fill_ratio": float(src.get("last_fill_ratio") or 0.0),
    }


def _compaction_slot_for(comp: dict[str, Any], chat: str | None) -> dict[str, Any]:
    """Read-only per-chat compaction backoff lookup (C6).

    Uses `comp['by_chat'][target_chat]` whenever per-chat tracking is active so one busy room's
    lock contention or no-gain backoff NEVER delays private `MAIN` (or another chat's) compaction.
    Falls back to top-level legacy fields ONLY when `by_chat` is empty."""
    target = str(chat or MAIN)
    by_chat = comp.get("by_chat")
    if isinstance(by_chat, dict) and by_chat:
        slot = by_chat.get(target)
        return _normalize_compaction_slot(slot) if isinstance(slot, dict) else _default_compaction_slot()
    return _normalize_compaction_slot(comp)


def _default_state() -> dict[str, Any]:
    return {
        "cursors": {
            "curate_experience": 0,
            "update_memory": 0,
            "evolve_tree": 0,
        },
        "processed_event_ids": [],
        "compaction": {
            **_default_compaction_slot(),
            "by_chat": {},
        },
        "conflicts": [],
        "shadow_candidates": [],
        "batches": [],
    }


def _is_redline_target(key: str, *, target_file: str = "", authority: str = "") -> bool:
    """Return True if a maintenance mutation targets an L4-immune red-line asset (I2)."""
    for candidate in (key, target_file):
        clean = str(candidate or "").strip().lower().replace("\\", "/")
        base = clean.rsplit("/", 1)[-1] if clean else ""
        if clean in PROTECTED_REDLINE_TARGETS or base in PROTECTED_REDLINE_TARGETS:
            return True
    if str(authority or "").strip().lower() == "owner":
        return True
    return False


class MaintenanceEngine:
    """Host-owned orthogonal self-maintenance engine attached to a `Life` instance."""

    def __init__(self, life):
        self.life = life
        self.identity = life.identity
        self.directory = Path(life.identity.directory)
        self.state_path = self.directory / "maintenance-state.json"
        self._lock_path = self.directory / ".maintenance.lock"
        self._lock = threading.RLock()
        self._compacting = False

    def _read_state_unlocked(self) -> dict[str, Any]:
        base = _default_state()
        if not self.state_path.exists():
            return base
        try:
            raw = json.loads(atomic_read_text(self.state_path))
        except (OSError, ValueError, TypeError):
            return base
        if not isinstance(raw, dict):
            return base
        cursors = {**base["cursors"], **(raw.get("cursors") if isinstance(raw.get("cursors"), dict) else {})}
        compaction = {**base["compaction"], **(raw.get("compaction") if isinstance(raw.get("compaction"), dict) else {})}
        raw_by_chat = compaction.get("by_chat") if isinstance(compaction.get("by_chat"), dict) else {}
        by_chat: dict[str, dict[str, Any]] = {}
        for cid, cslot in list(raw_by_chat.items())[-64:]:
            if isinstance(cid, str) and cid and isinstance(cslot, dict):
                by_chat[cid] = _normalize_compaction_slot(cslot)
        return {
            "cursors": {k: int(v or 0) for k, v in cursors.items()},
            "processed_event_ids": [str(x) for x in (raw.get("processed_event_ids") or ())][-400:],
            "compaction": {
                **_normalize_compaction_slot(compaction),
                "by_chat": by_chat,
            },
            "conflicts": list(raw.get("conflicts") or ())[-100:],
            "shadow_candidates": list(raw.get("shadow_candidates") or ())[-60:],
            "batches": list(raw.get("batches") or ())[-60:],
        }

    def _write_state_unlocked(self, st: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        atomic_write(
            self.state_path,
            json.dumps(st, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            private=True,
        )

    def state_snapshot(self) -> dict[str, Any]:
        """Read-only copy of persisted maintenance state."""
        with self._lock, file_lock(self._lock_path):
            return self._read_state_unlocked()

    def _estimate_context_fill_ratio(self, chat: str | None) -> float:
        """Estimate active conversation context fill ratio [0.0, 1.0+] purely from objective counts."""
        target = chat or MAIN
        sess = self.life.sessions.get(target)
        if sess is None:
            return 0.0
        try:
            messages = list(
                (sess._task_run.messages if getattr(sess, "_task_run", None) is not None else None)
                or (sess.state.get("messages") if isinstance(getattr(sess, "state", None), dict) else None)
                or ()
            )
            if not messages:
                return 0.0
            window = int(getattr(sess.chat, "context_window", None) or 0)
            if window <= 0:
                window = 128_000
            total_chars = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
            est_tokens = total_chars / 4.0
            return round(max(0.0, est_tokens / float(window)), 4)
        except Exception:
            return 0.0

    def _has_habit_evidence(self, after_seq: int) -> bool:
        """Objective check: whether at least 2 anchored non-maintenance business entries exist
        since the last `evolve_tree` cursor, excluding `transport_receipt`-only deliveries (I3/G3)."""
        try:
            entries = self.life.experience.uncurated_business_entries(after_seq=after_seq)
        except Exception:
            return False
        eligible = [
            e for e in entries
            if str(e.get("signal_kind") or "").strip().lower() != "transport_receipt"
        ]
        return len(eligible) >= 2

    def blackboard_facts(self, now: float, *, chat: str | None = None) -> dict[str, Any]:
        """Objective Blackboard measurements for Plane 4 (`self_maintenance`)."""
        st = self.state_snapshot()
        cursors = st["cursors"]
        comp = st["compaction"]
        try:
            uncurated = self.life.experience.count_uncurated_business(after_seq=int(cursors.get("curate_experience") or 0))
        except Exception:
            uncurated = 0
        fill_ratio = self._estimate_context_fill_ratio(chat)
        slot = _compaction_slot_for(comp, chat)
        backoff_until = float(slot.get("backoff_until") or 0.0)
        return {
            "context_fill_ratio": fill_ratio,
            "compacting": bool(self._compacting),
            "compact_backoff_ok": bool(float(now) >= backoff_until),
            "uncurated_experience": int(uncurated),
            "habit_evidence_ready": bool(self._has_habit_evidence(int(cursors.get("evolve_tree") or 0))),
        }

    def shadow_habits_context(self) -> str:
        """Render active `proposed`/`shadow` habit candidates for Plane 2 (`shadow_habits` provider,
        `chat_others == False` only; zero noise in shared rooms)."""
        st = self.state_snapshot()
        active = [
            c for c in st.get("shadow_candidates") or ()
            if isinstance(c, dict)
            and str(c.get("stage") or c.get("status") or "").strip().lower() in ("proposed", "shadow")
        ]
        if not active:
            return ""
        lines = ["Shadow habit candidates (proposed/shadow; host-verified adoption or owner confirmation required before active promotion):"]
        for c in active[-8:]:
            cid = str(c.get("id") or "")
            name = str(c.get("name") or "candidate")
            about = str(c.get("about") or "").strip()
            stage = str(c.get("stage") or c.get("status") or "shadow")
            seqs = c.get("source_event_seqs") or []
            adoptions = len(c.get("adoptions") or ())
            threshold = max(1, int(c.get("promotion_threshold") or DEFAULT_ADOPTION_THRESHOLD))
            has_ext = bool(c.get("has_external_signal", True))
            gate_note = (
                f"adoptions={adoptions}/{threshold}"
                if has_ext
                else "awaiting_owner_confirmation (no external goal signal)"
            )
            lines.append(f"- [{cid} | {stage} | {gate_note} | seqs={seqs}] {name}: {about}")
        return "\n".join(lines)

    def _record_maintenance_ledger(
        self,
        *,
        chat: str,
        skill: str,
        status: str,
        outcome: str,
        source_event_seqs: list[int] | None = None,
        branch: str | None = None,
        source_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Record an isomorphic maintenance action into the canonical personal action ledger.
        Uses identical provenance/initiator/channel_trust shape as waking actions, tagged
        `kind="maintenance"` so business counters exclude it (G9/G12)."""
        exp_place, _ = self.life._experience_place_and_trust(chat)
        return self.life.experience.record_self_action(
            chat=chat,
            place=exp_place,
            trust="private_owner",
            kind="maintenance",
            origin="habit",
            trigger=f"skill({skill})",
            trigger_event={
                "kind": "maintenance",
                "skill": skill,
                "initiator": "own",
                "channel_trust": "private_owner",
                "provenance": "own",
            },
            trigger_initiator="own",
            trigger_channel_trust="private_owner",
            branch=branch or skill,
            skill=skill,
            status=status,
            outcome=outcome,
            visibility="private",
            source_event_seqs=source_event_seqs,
            source_id=source_id,
        )

    def run_same_tick_maintenance(
        self,
        chat: str,
        items: list[dict[str, Any]],
        *,
        now: float | None = None,
    ) -> list[dict[str, Any]]:
        """Execute same-tick `self_maintenance` skills against ONE shared read-only on-disk
        `(epoch_read, max_seq, rows)` snapshot in deterministic fixed commit order (G8)."""
        ordered = sorted(
            items,
            key=lambda it: _MAINTENANCE_ORDER.get(
                str((it.get("answer") or {}).get("skill") or ""), 99
            ),
        )
        shared_snapshot = self.life.experience.read_snapshot()
        results: list[dict[str, Any]] = []
        for item in ordered:
            ans = item.get("answer") if isinstance(item.get("answer"), dict) else {}
            skill = str(ans.get("skill") or "").strip()
            branch = str(item.get("node") or skill)
            res = self.run_skill(chat, skill, snapshot=shared_snapshot, branch=branch, now=now)
            results.append({"skill": skill, "node": branch, **res})
        return results

    def run_skill(
        self,
        chat: str,
        skill: str,
        *,
        args: dict[str, Any] | None = None,
        snapshot: tuple[int, int, list[dict[str, Any]]] | None = None,
        branch: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        kw = dict(args or {})
        if skill == "builtin.compact_context":
            return self.run_compact_context(
                chat,
                emergency=bool(kw.get("emergency")),
                instructions=str(kw.get("instructions") or ""),
                fill_ratio=kw.get("fill_ratio"),
                post_fill_ratio=kw.get("post_fill_ratio"),
                branch=branch,
                now=now,
            )
        if skill == "builtin.curate_experience":
            return self.run_curate_experience(
                chat,
                snapshot=snapshot,
                source_event_id=kw.get("source_event_id"),
                summary_private=kw.get("summary_private"),
                summary_shared=kw.get("summary_shared"),
                branch=branch,
            )
        if skill == "builtin.update_memory":
            return self.run_update_memory(
                chat,
                snapshot=snapshot,
                proposals=kw.get("proposals"),
                capacity_policy=str(kw.get("capacity_policy") or "refuse"),
                source_event_id=kw.get("source_event_id"),
                branch=branch,
            )
        if skill == "builtin.evolve_tree":
            return self.run_evolve_tree(
                chat,
                snapshot=snapshot,
                candidates=kw.get("candidates"),
                source_event_id=kw.get("source_event_id"),
                branch=branch,
            )
        raise ValueError(f"unknown builtin maintenance skill: {skill!r}")

    def emergency_compact_context(
        self,
        chat: str,
        *,
        instructions: str = "",
        reason: str = "l4_context_overflow",
        now: float | None = None,
    ) -> dict[str, Any]:
        """L4 physical overflow preemption: immediately preempts backoff, bumps stream epoch
        to invalidate stale in-flight maintenance snapshots (G5), and runs compaction."""
        return self.run_compact_context(
            chat,
            emergency=True,
            instructions=instructions or f"L4 overflow recovery ({reason})",
            branch="l4_emergency_compaction",
            now=now,
        )

    def run_compact_context(
        self,
        chat: str,
        *,
        emergency: bool = False,
        instructions: str = "",
        fill_ratio: float | None = None,
        post_fill_ratio: float | None = None,
        branch: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """`builtin.compact_context` (I1 explicit exception + G5 epoch CAS + G12 debounce backoff)."""
        ts = float(self.life.clock() if now is None else now)
        chat_key = str(chat or MAIN)
        with self._lock:
            if self._compacting and not emergency:
                return {"ok": False, "end": "refused", "status": "already_compacting"}
            if not emergency and chat in getattr(self.life, "busy", ()):
                return {"ok": False, "end": "refused", "status": "chat_busy"}
            with file_lock(self._lock_path):
                st = self._read_state_unlocked()
                slot = _compaction_slot_for(st["compaction"], chat_key)
                backoff_until = float(slot.get("backoff_until") or 0.0)
                if not emergency and ts < backoff_until:
                    return {
                        "ok": False,
                        "end": "refused",
                        "status": "backoff_active",
                        "backoff_until": backoff_until,
                    }
            self._compacting = True
        try:
            pre_fill = float(fill_ratio) if fill_ratio is not None else self._estimate_context_fill_ratio(chat)
            # Emergency L4 preemption bumps epoch immediately so any concurrent maintenance
            # snapshot taken prior to overflow recovery is rejected via CAS (`discarded_stale_epoch`).
            new_epoch = self.life.experience.bump_epoch(
                "emergency_compact_context" if emergency else "compact_context"
            )
            sess = self.life._session(chat)
            result = sess.compact(instructions)
            if result.get("discarded_concurrent_turn"):
                discard_reason = str(result.get("discard_reason") or "concurrent_turn")
                lock_wait_s = float(result.get("lock_wait_seconds") or 0.0)
                lock_attempts = int(result.get("lock_attempts") or 1)
                with self._lock, file_lock(self._lock_path):
                    st = self._read_state_unlocked()
                    comp = st["compaction"]
                    by_chat = comp.setdefault("by_chat", {})
                    slot = _compaction_slot_for(comp, chat_key)
                    slot["last_attempt_at"] = ts
                    slot["last_discard_reason"] = discard_reason
                    streak = int(slot.get("consecutive_contention") or 0) + 1
                    slot["consecutive_contention"] = streak
                    if not emergency:
                        delay = min(
                            _COMPACT_CONTENTION_MAX_BACKOFF,
                            _COMPACT_CONTENTION_BASE_BACKOFF * (2 ** min(streak - 1, 4)),
                        )
                        slot["backoff_until"] = max(float(slot.get("backoff_until") or 0.0), ts + delay)
                    by_chat[chat_key] = slot
                    # Mirror latest slot onto top-level compaction fields for backward-compat observability.
                    for k in ("last_attempt_at", "backoff_until", "consecutive_no_gain", "consecutive_contention", "last_discard_reason", "last_fill_ratio"):
                        comp[k] = slot[k]
                    self._write_state_unlocked(st)
                    backoff_out = float(slot["backoff_until"])
                _LOG.info(
                    "compact_context discarded (%s) chat=%s epoch=%s wait=%.4fs attempts=%d streak=%d backoff_until=%.1f",
                    discard_reason,
                    chat,
                    new_epoch,
                    lock_wait_s,
                    lock_attempts,
                    streak,
                    backoff_out,
                )
                self._record_maintenance_ledger(
                    chat=chat,
                    skill="builtin.compact_context",
                    status="handled",
                    outcome=(
                        f"compact_context skipped ({discard_reason}; wait={lock_wait_s:.3f}s, "
                        f"attempts={lock_attempts}, streak={streak}"
                        + (f", backoff={max(0.0, backoff_out - ts):.1f}s" if backoff_out > ts else "")
                        + ")"
                    ),
                    branch=branch or "context_compaction",
                )
                return {
                    "ok": False,
                    "end": "done",
                    "status": "discarded_concurrent_turn",
                    "discard_reason": discard_reason,
                    "lock_wait_seconds": lock_wait_s,
                    "lock_attempts": lock_attempts,
                    "consecutive_contention": streak,
                    "backoff_until": backoff_out,
                    "compacted": False,
                    "epoch": new_epoch,
                    "emergency": emergency,
                }
            compacted = bool(result.get("compacted"))
            after_fill = (
                float(post_fill_ratio)
                if post_fill_ratio is not None
                else self._estimate_context_fill_ratio(chat)
            )
            gain = pre_fill - after_fill
            # G12 debounce circuit-breaker: if compaction failed to reduce below threshold OR
            # reduction was below minimum margin, enter exponential backoff to prevent tight loops.
            needs_backoff = bool(
                (not compacted)
                or (pre_fill >= _COMPACT_THRESHOLD and (after_fill >= _COMPACT_THRESHOLD or gain < _COMPACT_MIN_GAIN))
            )
            real_reduction = bool(compacted and gain >= _COMPACT_MIN_GAIN and after_fill < _COMPACT_THRESHOLD)
            with self._lock, file_lock(self._lock_path):
                st = self._read_state_unlocked()
                comp = st["compaction"]
                by_chat = comp.setdefault("by_chat", {})
                slot = _compaction_slot_for(comp, chat_key)
                slot["last_attempt_at"] = ts
                slot["last_fill_ratio"] = after_fill
                if needs_backoff and not emergency:
                    n = int(slot.get("consecutive_no_gain") or 0) + 1
                    delay = min(_COMPACT_MAX_BACKOFF_SECONDS, _COMPACT_BASE_BACKOFF_SECONDS * (2 ** (n - 1)))
                    slot["consecutive_no_gain"] = n
                    slot["backoff_until"] = max(float(slot.get("backoff_until") or 0.0), ts + delay)
                elif emergency and not real_reduction:
                    # C3: An emergency compaction that gained nothing MUST keep any armed backoff intact.
                    pass
                else:
                    slot["consecutive_no_gain"] = 0
                    slot["consecutive_contention"] = 0
                    slot["last_discard_reason"] = ""
                    slot["backoff_until"] = 0.0
                by_chat[chat_key] = slot
                for k in ("last_attempt_at", "backoff_until", "consecutive_no_gain", "consecutive_contention", "last_discard_reason", "last_fill_ratio"):
                    comp[k] = slot[k]
                self._write_state_unlocked(st)
                backoff_out = float(slot["backoff_until"])
            ledger_status = "completed" if compacted else "handled"
            outcome = (
                f"compacted {int(result.get('messages') or 0)} messages (epoch={new_epoch}, "
                f"fill {pre_fill:.2f}->{after_fill:.2f}"
                + (", backoff armed" if backoff_out > ts else "")
                + ")"
            )
            self._record_maintenance_ledger(
                chat=chat,
                skill="builtin.compact_context",
                status=ledger_status,
                outcome=outcome,
                branch=branch or "context_compaction",
            )
            return {
                "ok": True,
                "end": "done",
                "status": "compacted" if compacted else "no_op",
                "compacted": compacted,
                "messages": int(result.get("messages") or 0),
                "epoch": new_epoch,
                "pre_fill_ratio": pre_fill,
                "post_fill_ratio": after_fill,
                "backoff_until": backoff_out,
                "emergency": emergency,
            }
        except Exception as err:
            self._record_maintenance_ledger(
                chat=chat,
                skill="builtin.compact_context",
                status="failed",
                outcome=f"compact_context failed: {type(err).__name__}: {err}",
                branch=branch or "context_compaction",
            )
            return {"ok": False, "end": "failed", "status": "failed", "error": str(err)}
        finally:
            with self._lock:
                self._compacting = False

    def run_curate_experience(
        self,
        chat: str,
        *,
        snapshot: tuple[int, int, list[dict[str, Any]]] | None = None,
        source_event_id: str | None = None,
        summary_private: str | None = None,
        summary_shared: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """`builtin.curate_experience` (I1 on-disk only + I7 epoch CAS + I8 visibility split + G9 atomic cursor)."""
        epoch_read, _max_seq, rows = snapshot if snapshot is not None else self.life.experience.read_snapshot()
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            if source_event_id and str(source_event_id) in st["processed_event_ids"]:
                return {"ok": True, "end": "done", "status": "already_processed", "written": []}
            cursor = int(st["cursors"].get("curate_experience") or 0)
        business = [
            r for r in rows
            if int(r.get("seq") or 0) > cursor and r.get("kind") != "maintenance"
        ]
        if not business:
            return {"ok": True, "end": "done", "status": "idle", "written": [], "cursor": cursor}
        source_seqs = [int(r["seq"]) for r in business]
        new_cursor = max(source_seqs)
        batch_id = f"cur-{sha256(f'{epoch_read}|{source_seqs}')[:10]}"
        write_res = self.life.experience.write_curated_summary(
            source_seqs,
            summary_private=summary_private,
            summary_shared=summary_shared,
            expected_epoch=epoch_read,
            batch_id=batch_id,
        )
        if not write_res.get("ok"):
            return {
                "ok": False,
                "end": "done",
                "status": str(write_res.get("status") or "discarded_stale_epoch"),
                "expected_epoch": epoch_read,
                "current_epoch": write_res.get("current_epoch"),
                "written": [],
            }
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            st["cursors"]["curate_experience"] = max(int(st["cursors"].get("curate_experience") or 0), new_cursor)
            if source_event_id:
                st["processed_event_ids"].append(str(source_event_id))
                st["processed_event_ids"] = st["processed_event_ids"][-400:]
            st["batches"].append({
                "id": batch_id,
                "skill": "builtin.curate_experience",
                "epoch": epoch_read,
                "source_event_seqs": source_seqs,
                "written_ids": [w["id"] for w in (write_res.get("written") or ())],
                "split": bool(write_res.get("split")),
                "time": float(self.life.clock()),
            })
            st["batches"] = st["batches"][-60:]
            self._write_state_unlocked(st)
        written = write_res.get("written") or []
        self._record_maintenance_ledger(
            chat=chat,
            skill="builtin.curate_experience",
            status="completed",
            outcome=f"curated {len(source_seqs)} experience entries into {len(written)} summary record(s) (split={bool(write_res.get('split'))})",
            source_event_seqs=source_seqs,
            branch=branch or "experience_curation",
            source_id=f"maint-curate-{batch_id}",
        )
        return {
            "ok": True,
            "end": "done",
            "status": "committed",
            "batch_id": batch_id,
            "epoch": epoch_read,
            "cursor": new_cursor,
            "split": bool(write_res.get("split")),
            "source_event_seqs": source_seqs,
            "written": written,
        }

    def run_update_memory(
        self,
        chat: str,
        *,
        snapshot: tuple[int, int, list[dict[str, Any]]] | None = None,
        proposals: list[dict[str, Any]] | None = None,
        capacity_policy: str = "refuse",
        source_event_id: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """`builtin.update_memory` (I1 on-disk anchor & conflict mark-never-overwrite + I2 red-line
        immunity + I5/G10 explicit capacity policy & write read-back verification + I7 epoch CAS)."""
        epoch_read, _max_seq, rows = snapshot if snapshot is not None else self.life.experience.read_snapshot()
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            if source_event_id and str(source_event_id) in st["processed_event_ids"]:
                return {"ok": True, "end": "done", "status": "already_processed", "written": []}
            cursor = int(st["cursors"].get("update_memory") or 0)
        on_disk_by_seq = {int(r["seq"]): r for r in rows if r.get("kind") != "maintenance"}
        business = [r for r in rows if int(r.get("seq") or 0) > cursor and r.get("kind") != "maintenance"]
        if proposals is None:
            if not business:
                return {"ok": True, "end": "done", "status": "idle", "written": [], "cursor": cursor}
            # No explicit structured memory proposals supplied -> advance cursor cleanly without inventing facts.
            new_cursor = max(int(r["seq"]) for r in business)
            if not self.life.experience.verify_epoch(epoch_read):
                return {"ok": False, "end": "done", "status": "discarded_stale_epoch", "written": []}
            with self._lock, file_lock(self._lock_path):
                st = self._read_state_unlocked()
                st["cursors"]["update_memory"] = max(int(st["cursors"].get("update_memory") or 0), new_cursor)
                if source_event_id:
                    st["processed_event_ids"].append(str(source_event_id))
                    st["processed_event_ids"] = st["processed_event_ids"][-400:]
                self._write_state_unlocked(st)
            self._record_maintenance_ledger(
                chat=chat,
                skill="builtin.update_memory",
                status="handled",
                outcome=f"scanned {len(business)} on-disk events (no new declarative facts to write)",
                source_event_seqs=[int(r["seq"]) for r in business],
                branch=branch or "memory_consolidation",
            )
            return {"ok": True, "end": "done", "status": "scanned_no_writes", "written": [], "cursor": new_cursor}

        if not self.life.experience.verify_epoch(epoch_read):
            return {"ok": False, "end": "done", "status": "discarded_stale_epoch", "written": []}

        written: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        touched_seqs: list[int] = []

        for prop in proposals:
            if not isinstance(prop, dict):
                rejected.append({"reason": "invalid_proposal"})
                continue
            key = str(prop.get("key") or "").strip()
            text = str(prop.get("text") or "").strip()
            scope = str(prop.get("scope") or "private").strip().lower()
            if scope == "global":
                scope = "private"
            target_file = str(prop.get("file") or prop.get("target") or "").strip()
            authority = str(prop.get("authority") or "").strip()
            seqs = [int(s) for s in (prop.get("source_event_seqs") or ()) if isinstance(s, int) and s > 0]

            # I2: Red-line immunity (SOUL.md, USER.md, owner norms).
            if _is_redline_target(key, target_file=target_file, authority=authority):
                rejected.append({"key": key or target_file, "reason": "blocked_redline"})
                continue
            if not key or not text:
                rejected.append({"key": key, "reason": "empty_key_or_text"})
                continue
            # I1 / G1: Strict on-disk source_event_seqs anchoring (forbid unanchored/memory-only synthesis).
            if not seqs or any(s not in on_disk_by_seq for s in seqs):
                rejected.append({"key": key, "reason": "unanchored_source_event_seqs", "source_event_seqs": seqs})
                continue

            # I8: Derive visibility conservatively — if ANY cited source is private, mark visibility='private'.
            cited_rows = [on_disk_by_seq[s] for s in seqs]
            any_private = any(
                str(r.get("visibility") or "") == "private" or str(r.get("trust") or "") == "private_owner"
                for r in cited_rows
            )
            visibility = "private" if any_private else str(prop.get("visibility") or "shared").strip().lower()
            if visibility not in ("private", "shared"):
                visibility = "private"

            # I1 / G6: Waking-priority conflict arbitration — mark conflict, NEVER overwrite waking memory!
            mem_before = self.identity.memory(private=True)
            existing_entries = mem_before.get("entries") or {}
            prev_entry = existing_entries.get(key)
            if isinstance(prev_entry, dict):
                prev_src = str(prev_entry.get("source") or "").strip()
                prev_text = str(prev_entry.get("text") or "").strip()
                if prev_src not in ("builtin.update_memory", "maintenance") and prev_text != text:
                    conflicts.append({
                        "key": key,
                        "waking_source": prev_src,
                        "waking_text": prev_text,
                        "proposed_text": text,
                        "source_event_seqs": seqs,
                        "time": float(self.life.clock()),
                    })
                    continue

            # I7 / G5: Re-verify epoch right before persistence.
            if not self.life.experience.verify_epoch(epoch_read):
                return {
                    "ok": False,
                    "end": "done",
                    "status": "discarded_stale_epoch",
                    "written": written,
                    "conflicts": conflicts,
                    "rejected": rejected,
                }

            # I5 / G10 + E3: Explicit capacity policy (hard MEMORY_CHARS cap + hot-budget cap) +
            # mandatory write read-back verification.
            place = prop.get("place") if scope == "project" else None
            # Check hard capacity first so hard-limit overflows report `capacity_reached` (E1),
            # while hot-budget overflows on non-full memory report `hot_budget_exceeded` (E3).
            hard_cap_projected = False
            try:
                from .state import MEMORY_CHARS
                active_rows = self.identity._all_entries(archived=False)
                projected_map = {r["file"]: r["text"] for r in active_rows}
                projected_map[f"__probe_{key}"] = text
                hard_cap_projected = len(json.dumps(projected_map, ensure_ascii=False)) > MEMORY_CHARS
            except Exception:
                hard_cap_projected = False

            if not hard_cap_projected and scope in ("private", "project", "chat") and hasattr(self.identity, "memory_state_stats"):
                try:
                    mstats = self.identity.memory_state_stats()
                except Exception:
                    mstats = {}
                hot_chars = mstats.get("hot_chars")
                hot_limit = int(mstats.get("hot_limit") or 0)
                if isinstance(hot_chars, (int, float)) and hot_limit > 0:
                    prev_len = len(str(prev_entry.get("text") or "")) if isinstance(prev_entry, dict) else 0
                    projected_hot = int(hot_chars) - prev_len + len(text)
                    if int(hot_chars) >= hot_limit or projected_hot > hot_limit:
                        if capacity_policy == "evict_oldest_maintenance":
                            all_entries = self.identity.memory(private=True).get("entries") or {}
                            maint_keys = sorted(
                                (
                                    (float(v.get("updated") or v.get("created") or 0.0), k)
                                    for k, v in all_entries.items()
                                    if isinstance(v, dict)
                                    and str(v.get("source") or "") == "builtin.update_memory"
                                    and str(v.get("scope") or "private") == scope
                                    and k != key
                                ),
                                key=lambda pair: pair[0],
                            )
                            if maint_keys:
                                try:
                                    self.identity.forget(maint_keys[0][1], scope=scope)
                                except Exception:
                                    pass
                            mstats2 = self.identity.memory_state_stats()
                            hot_chars2 = int(mstats2.get("hot_chars") or 0)
                            if hot_chars2 >= hot_limit or hot_chars2 - prev_len + len(text) > hot_limit:
                                rejected.append({
                                    "key": key,
                                    "reason": "hot_budget_exceeded",
                                    "hot_chars": hot_chars2,
                                    "hot_limit": hot_limit,
                                })
                                continue
                        else:
                            rejected.append({
                                "key": key,
                                "reason": "hot_budget_exceeded",
                                "hot_chars": int(hot_chars),
                                "hot_limit": hot_limit,
                            })
                            continue

            write_err: str | None = None
            rev_before_write = int(self.identity.memory(private=True).get("revision") or 0)
            for attempt in range(2):
                try:
                    rev = int(self.identity.memory(private=True).get("revision") or 0)
                    self.identity.remember(
                        key,
                        text,
                        source="builtin.update_memory",
                        expected=rev,
                        scope=scope,
                        place=place,
                        chat=chat if scope == "chat" else None,
                        visibility=visibility,
                    )
                    write_err = None
                    break
                except ValueError as err:
                    msg = str(err)
                    if (
                        attempt == 0
                        and capacity_policy == "evict_oldest_maintenance"
                        and ("capacity" in msg.lower() or "full" in msg.lower() or "limit" in msg.lower())
                    ):
                        # Evict oldest maintenance-authored entry in same scope and retry once.
                        all_entries = self.identity.memory(private=True).get("entries") or {}
                        maint_keys = sorted(
                            (
                                (float(v.get("updated") or v.get("created") or 0.0), k)
                                for k, v in all_entries.items()
                                if isinstance(v, dict)
                                and str(v.get("source") or "") == "builtin.update_memory"
                                and str(v.get("scope") or "private") == scope
                                and k != key
                            ),
                            key=lambda pair: pair[0],
                        )
                        if maint_keys:
                            try:
                                self.identity.forget(maint_keys[0][1], scope=scope)
                                continue
                            except Exception:
                                pass
                    write_err = msg
                    break

            if write_err is not None:
                reason_code = (
                    "capacity_reached"
                    if ("capacity" in write_err.lower() or "full" in write_err.lower() or "limit" in write_err.lower())
                    else "refused"
                )
                rejected.append({"key": key, "reason": reason_code, "error": write_err})
                continue

            # Mandatory read-back verification (I5 / G10): verify exact persisted entry on disk.
            mem_after = self.identity.memory(private=True)
            verified_entries = mem_after.get("entries") or {}
            landed = verified_entries.get(key)
            if not isinstance(landed, dict) or str(landed.get("text") or "").strip() != text:
                rejected.append({"key": key, "reason": "readback_mismatch"})
                continue

            # G3 anti-self-loop: maintenance memory writes MUST NOT increment `memory_delta_count`
            # and falsely re-trigger dreaming.
            rev_after_write = int(mem_after.get("revision") or 0)
            learning = getattr(self.life, "learning", None)
            if learning is not None and isinstance(getattr(learning, "state", None), dict):
                with learning._lock:
                    maint_revs = dict(learning.state.get("maintenance_memory_revs") or {})
                    maint_revs[key] = rev_after_write
                    learning.state["maintenance_memory_revs"] = maint_revs
                    last_c_rev = learning.state.get("last_consolidated_memory_rev")
                    if last_c_rev is not None and int(last_c_rev) == rev_before_write:
                        learning.state["last_consolidated_memory_rev"] = rev_after_write
                    learning._save()

            touched_seqs.extend(seqs)
            written.append({
                "key": key,
                "scope": scope,
                "visibility": visibility,
                "source_event_seqs": seqs,
            })

        new_cursor = max([cursor, *(touched_seqs or [cursor])])
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            if conflicts:
                st["conflicts"].extend(conflicts)
                st["conflicts"] = st["conflicts"][-100:]
            if not rejected:
                st["cursors"]["update_memory"] = max(int(st["cursors"].get("update_memory") or 0), new_cursor)
                if source_event_id:
                    st["processed_event_ids"].append(str(source_event_id))
                    st["processed_event_ids"] = st["processed_event_ids"][-400:]
            self._write_state_unlocked(st)

        has_hard_failure = any(
            r.get("reason") in ("capacity_reached", "hot_budget_exceeded", "refused", "readback_mismatch", "blocked_redline", "unanchored_source_event_seqs")
            for r in rejected
        )
        status_out = "failed" if (has_hard_failure and not written) else ("partial" if has_hard_failure else "committed")
        ledger_status = "failed" if has_hard_failure else ("completed" if written else "handled")
        outcome_bits = [f"written={len(written)}", f"conflicts={len(conflicts)}", f"rejected={len(rejected)}"]
        if rejected:
            outcome_bits.append("reasons=" + ",".join(str(r.get("reason") or "error") for r in rejected[:4]))
        self._record_maintenance_ledger(
            chat=chat,
            skill="builtin.update_memory",
            status=ledger_status,
            outcome="update_memory: " + " ".join(outcome_bits),
            source_event_seqs=sorted(set(touched_seqs)) or None,
            branch=branch or "memory_consolidation",
        )
        return {
            "ok": not has_hard_failure,
            "end": "failed" if has_hard_failure else "done",
            "status": status_out,
            "epoch": epoch_read,
            "cursor": new_cursor,
            "written": written,
            "conflicts": conflicts,
            "rejected": rejected,
        }

    def run_evolve_tree(
        self,
        chat: str,
        *,
        snapshot: tuple[int, int, list[dict[str, Any]]] | None = None,
        candidates: list[dict[str, Any]] | None = None,
        source_event_id: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """`builtin.evolve_tree` (I1 on-disk anchor + I2 hard-node immunity + I4 shadow-only
        staging / no self-promotion + real Tree.preview validation + I7 epoch CAS)."""
        epoch_read, _max_seq, rows = snapshot if snapshot is not None else self.life.experience.read_snapshot()
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            if source_event_id and str(source_event_id) in st["processed_event_ids"]:
                return {"ok": True, "end": "done", "status": "already_processed", "staged": []}
            cursor = int(st["cursors"].get("evolve_tree") or 0)
        on_disk_by_seq = {int(r["seq"]): r for r in rows if r.get("kind") != "maintenance"}
        business = [r for r in rows if int(r.get("seq") or 0) > cursor and r.get("kind") != "maintenance"]
        if candidates is None:
            if not business:
                return {"ok": True, "end": "done", "status": "idle", "staged": [], "cursor": cursor}
            new_cursor = max(int(r["seq"]) for r in business)
            if not self.life.experience.verify_epoch(epoch_read):
                return {"ok": False, "end": "done", "status": "discarded_stale_epoch", "staged": []}
            with self._lock, file_lock(self._lock_path):
                st = self._read_state_unlocked()
                st["cursors"]["evolve_tree"] = max(int(st["cursors"].get("evolve_tree") or 0), new_cursor)
                if source_event_id:
                    st["processed_event_ids"].append(str(source_event_id))
                    st["processed_event_ids"] = st["processed_event_ids"][-400:]
                self._write_state_unlocked(st)
            self._record_maintenance_ledger(
                chat=chat,
                skill="builtin.evolve_tree",
                status="handled",
                outcome=f"evaluated {len(business)} on-disk events (no new tree candidates staged)",
                source_event_seqs=[int(r["seq"]) for r in business],
                branch=branch or "tree_evolution",
            )
            return {"ok": True, "end": "done", "status": "evaluated_no_candidates", "staged": [], "cursor": new_cursor}

        if not self.life.experience.verify_epoch(epoch_read):
            return {"ok": False, "end": "done", "status": "discarded_stale_epoch", "staged": []}

        staged: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        touched_seqs: list[int] = []

        for cand in candidates:
            if not isinstance(cand, dict):
                rejected.append({"reason": "invalid_candidate"})
                continue
            name = str(cand.get("name") or "").strip()
            op = str(cand.get("op") or "add").strip()
            seqs = [int(s) for s in (cand.get("source_event_seqs") or ()) if isinstance(s, int) and s > 0]
            # G1 / I1: Reject unanchored or forged candidates!
            if not seqs or any(s not in on_disk_by_seq for s in seqs):
                rejected.append({"name": name, "reason": "unanchored_source_event_seqs", "source_event_seqs": seqs})
                continue
            # I3 / G3: Repeated transport_receipt-only deliveries NEVER compile habits!
            cited_rows = [on_disk_by_seq[s] for s in seqs]
            if all(str(r.get("signal_kind") or "").strip().lower() == "transport_receipt" for r in cited_rows):
                rejected.append({"name": name, "reason": "transport_receipt_only", "source_event_seqs": seqs})
                continue
            # I4 / G2: Offline evolution NEVER self-promotes directly to active!
            req_stage = str(cand.get("stage") or cand.get("target_status") or "shadow").strip().lower()
            if req_stage == "active":
                rejected.append({"name": name, "reason": "self_promotion_forbidden"})
                continue
            if req_stage not in ("proposed", "shadow"):
                req_stage = "shadow"
            # I2: Hard invariant nodes are strictly immutable to offline maintenance.
            existing_node = self.life.tree.node(name) if name else None
            if existing_node is not None and existing_node.get("invariant") == "hard":
                rejected.append({"name": name, "reason": "blocked_hard_invariant"})
                continue
            # Real dry-run validation via PolicyCompiler.preview_evolve (in-memory Tree.evolve +
            # Invariant Gate + Kleene 3-valued decision-trace replay).
            preview_kw = {
                k: v for k, v in cand.items()
                if k in ("name", "about", "when", "do", "parent", "under", "kind", "policy", "before", "after", "target", "decorator", "ops")
                and v is not None
            }
            try:
                skills_map = {s["name"]: s for s in self.life.learning.skills()}
                preview_res = self.life.compiler.preview_evolve(
                    authority="own",
                    request={**preview_kw, "preview_op": op},
                    chat=chat,
                    skills=skills_map,
                    places=self.life.places,
                )
            except Exception as err:
                rejected.append({"name": name, "reason": "preview_failed", "error": str(err)})
                continue
            if not self.life.experience.verify_epoch(epoch_read):
                return {"ok": False, "end": "done", "status": "discarded_stale_epoch", "staged": staged, "rejected": rejected}
            cid = f"shd-{sha256(f'{name}|{op}|{seqs}')[:10]}"
            has_ext_signal = bool(cand.get("has_external_signal", True)) and not bool(
                cand.get("requires_owner_confirmation")
            )
            threshold = max(1, int(cand.get("promotion_threshold") or DEFAULT_ADOPTION_THRESHOLD))
            proposed_action = _derive_proposed_action(cand, preview_kw)
            record = {
                "id": cid,
                "name": name,
                "op": op,
                "about": str(cand.get("about") or name),
                "spec": preview_kw,
                "stage": req_stage,
                "status": req_stage,
                "has_external_signal": has_ext_signal,
                "promotion_threshold": threshold,
                "proposed_action": proposed_action,
                "source_event_seqs": seqs,
                "adoptions": [],
                "adoption_event_ids": [],
                "first_fire_reported": False,
                "preview": {
                    "replayed": int(preview_res.get("replayed") or 0) if isinstance(preview_res, dict) else 0,
                },
                "epoch": epoch_read,
                "created_at": float(self.life.clock()),
            }
            staged.append(record)
            touched_seqs.extend(seqs)

        new_cursor = max([cursor, *(touched_seqs or [cursor])])
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            existing_ids = {c.get("id") for c in st["shadow_candidates"]}
            for rec in staged:
                if rec["id"] not in existing_ids:
                    st["shadow_candidates"].append(rec)
                    existing_ids.add(rec["id"])
            st["shadow_candidates"] = st["shadow_candidates"][-60:]
            if staged or not rejected:
                st["cursors"]["evolve_tree"] = max(int(st["cursors"].get("evolve_tree") or 0), new_cursor)
                if source_event_id:
                    st["processed_event_ids"].append(str(source_event_id))
                    st["processed_event_ids"] = st["processed_event_ids"][-400:]
            self._write_state_unlocked(st)

        ok_out = bool(not rejected or staged)
        self._record_maintenance_ledger(
            chat=chat,
            skill="builtin.evolve_tree",
            status="completed" if staged else ("failed" if rejected else "handled"),
            outcome=f"evolve_tree: staged={len(staged)} shadow candidate(s), rejected={len(rejected)}",
            source_event_seqs=sorted(set(touched_seqs)) or None,
            branch=branch or "tree_evolution",
        )
        return {
            "ok": ok_out and not rejected,
            "end": "done" if (ok_out and not rejected) else "failed",
            "status": "staged_shadow" if (staged and not rejected) else ("rejected" if rejected else "idle"),
            "epoch": epoch_read,
            "cursor": new_cursor,
            "staged": staged,
            "rejected": rejected,
        }

    def reconcile_shadow_adoption(
        self,
        *,
        action: dict[str, Any] | None = None,
        action_id: str | None = None,
        action_seq: int | None = None,
        source_event_id: str | None = None,
        signal_kind: str | None = None,
        signal_source: str = "host",
        auto_promote: bool = True,
        chat: str = MAIN,
    ) -> dict[str, Any]:
        """Host-matched shadow habit adoption counting (I4 / G2 / G9).

        - Strictly verifies the executed action exists on disk in `ExperienceStream` as a
          host-recorded `kind='self_action'`, `actor='self'`, `status='completed'` row.
        - Rejects verbal model self-reports (`signal_source='model_self_report'`) and
          `transport_receipt`-only entries (requires external `goal_completion`).
        - Deduplicates adoptions idempotently by `source_event_id` (crash-safe, G9).
        - Keeps habits with `has_external_signal=False` in `shadow` awaiting owner confirmation.
        - Auto-promotes `has_external_signal=True` habits via the L4 `promote_shadow_candidate`
          gate once `adoption_count >= promotion_threshold` (default 3)."""
        clean_sig_src = str(signal_source or "host").strip().lower()
        if clean_sig_src == "model_self_report":
            return {
                "ok": False,
                "status": "rejected",
                "reason": "verbal_self_report_rejected",
                "matched": [],
                "promoted": [],
            }

        # Resolve canonical on-disk ActionLedger row strictly (A3: action_id + seq MUST co-match).
        entries = self.life.experience.entries()
        want_aid = str(action_id or (action.get("action_id") if isinstance(action, dict) else "") or "").strip()
        want_seq = action_seq if action_seq is not None else (
            action.get("seq") if isinstance(action, dict) and isinstance(action.get("seq"), int) else None
        )
        disk_row, resolve_err = _resolve_verified_action_row(
            entries,
            action_id=want_aid or None,
            action_seq=want_seq,
        )
        if disk_row is None:
            return {
                "ok": False,
                "status": "rejected",
                "reason": resolve_err or "unverified_action",
                "matched": [],
                "promoted": [],
            }
        if disk_row.get("kind") != "self_action" or disk_row.get("actor") != "self":
            return {
                "ok": False,
                "status": "rejected",
                "reason": "verbal_self_report_rejected",
                "matched": [],
                "promoted": [],
            }
        if disk_row.get("status") != "completed":
            return {
                "ok": False,
                "status": "rejected",
                "reason": "action_not_completed",
                "matched": [],
                "promoted": [],
            }

        # A2: Classify strictly from the verified on-disk ledger row.
        # NEVER allow a caller-supplied `signal_kind='goal_completion'` argument to upgrade a
        # `transport_receipt` or unclassified disk row!
        disk_signal = classify_action_signal(disk_row)
        if signal_kind is not None and str(signal_kind).strip().lower() == "transport_receipt":
            return {
                "ok": False,
                "status": "rejected",
                "reason": "transport_receipt_not_goal_completion",
                "signal_kind": "transport_receipt",
                "matched": [],
                "promoted": [],
            }
        if disk_signal != "goal_completion":
            return {
                "ok": False,
                "status": "rejected",
                "reason": "transport_receipt_not_goal_completion" if disk_signal == "transport_receipt" else "missing_goal_completion",
                "signal_kind": disk_signal,
                "matched": [],
                "promoted": [],
            }

        disk_seq = int(disk_row["seq"])
        disk_aid = str(disk_row.get("action_id") or "").strip()
        row_key = f"seq:{disk_seq}|{disk_aid}"
        dedupe_id = str(
            source_event_id
            or disk_row.get("source_id")
            or disk_aid
            or f"seq:{disk_seq}"
        ).strip()

        matched: list[dict[str, Any]] = []
        ready_to_promote: list[str] = []
        now_ts = float(self.life.clock())

        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            dirty = False
            for cand in st["shadow_candidates"]:
                if not isinstance(cand, dict):
                    continue
                stage = str(cand.get("stage") or cand.get("status") or "").strip().lower()
                if stage not in ("proposed", "shadow"):
                    continue
                is_match, matched_by = _action_matches_candidate(disk_row, cand)
                if not is_match:
                    continue
                cid = str(cand.get("id") or "")
                adoptions = list(cand.get("adoptions") or ())
                seen_ids = set(str(x) for x in (cand.get("adoption_event_ids") or ()))
                seen_row_keys: set[str] = set()
                seen_seqs: set[int] = set()
                seen_aids: set[str] = set()
                for a in adoptions:
                    if not isinstance(a, dict):
                        continue
                    if a.get("source_event_id"):
                        seen_ids.add(str(a["source_event_id"]))
                    if a.get("row_key"):
                        seen_row_keys.add(str(a["row_key"]))
                    if isinstance(a.get("seq"), int):
                        a_seq = int(a["seq"])
                        a_aid = str(a.get("action_id") or "").strip()
                        seen_seqs.add(a_seq)
                        seen_row_keys.add(f"seq:{a_seq}|{a_aid}")
                    if a.get("action_id"):
                        seen_aids.add(str(a["action_id"]).strip())
                has_ext = bool(cand.get("has_external_signal", True))
                threshold = max(1, int(cand.get("promotion_threshold") or DEFAULT_ADOPTION_THRESHOLD))
                if not has_ext:
                    # I4/G2: Habits without external completion signals stay in shadow awaiting owner confirmation.
                    if stage == "proposed":
                        cand["stage"] = "shadow"
                        cand["status"] = "shadow"
                        dirty = True
                    cand["awaiting_owner_confirmation"] = True
                    matched.append({
                        "id": cid,
                        "name": cand.get("name"),
                        "stage": "shadow",
                        "adoption_count": len(adoptions),
                        "required": threshold,
                        "awaiting_owner_confirmation": True,
                        "deduplicated": False,
                    })
                    continue
                is_dup = (
                    dedupe_id in seen_ids
                    or row_key in seen_row_keys
                    or disk_seq in seen_seqs
                    or (bool(disk_aid) and disk_aid in seen_aids)
                )
                if is_dup:
                    matched.append({
                        "id": cid,
                        "name": cand.get("name"),
                        "stage": stage,
                        "adoption_count": len(adoptions),
                        "required": threshold,
                        "deduplicated": True,
                    })
                    continue
                adoptions.append({
                    "source_event_id": dedupe_id,
                    "row_key": row_key,
                    "action_id": disk_aid,
                    "seq": disk_seq,
                    "signal_kind": "goal_completion",
                    "host_verified": True,
                    "matched_by": matched_by,
                    "time": now_ts,
                })
                seen_ids.add(dedupe_id)
                cand["adoptions"] = adoptions
                cand["adoption_event_ids"] = sorted(seen_ids)
                cand["stage"] = "shadow"
                cand["status"] = "shadow"
                dirty = True
                matched.append({
                    "id": cid,
                    "name": cand.get("name"),
                    "stage": "shadow",
                    "adoption_count": len(adoptions),
                    "required": threshold,
                    "deduplicated": False,
                })
                if auto_promote and len(adoptions) >= threshold:
                    ready_to_promote.append(cid)
            if dirty:
                self._write_state_unlocked(st)

        promoted: list[dict[str, Any]] = []
        for cid in ready_to_promote:
            pres = self.promote_shadow_candidate(cid, authority="own", chat=chat)
            if pres.get("ok") and pres.get("status") == "promoted":
                promoted.append(pres)

        return {
            "ok": True,
            "status": "reconciled",
            "source_event_id": dedupe_id,
            "matched": matched,
            "promoted": promoted,
        }

    def promote_shadow_candidate(
        self,
        candidate_id_or_name: str,
        *,
        authority: str = "own",
        confirm: bool = False,
        chat: str = MAIN,
    ) -> dict[str, Any]:
        """L4 No-Self-Promotion Gate (I4 / G2 / A3 / A4): promote a `proposed`/`shadow` habit
        candidate to `active` ONLY when either:
        (a) `authority == 'owner'` explicitly confirms it, OR
        (b) `has_external_signal` is True AND `>= promotion_threshold` (default 3) UNIQUE
            on-disk host-verified `goal_completion` `ExperienceStream` rows matching the
            candidate's current action/spec have been recorded.

        Refuses fail-closed in all other cases."""
        target = str(candidate_id_or_name or "").strip()
        if not target:
            return {"ok": False, "status": "refused", "reason": "missing_candidate_id"}
        eff_auth = str(authority or "own").strip().lower()
        is_owner_confirm = (eff_auth == "owner" and bool(confirm))

        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            cand = next(
                (
                    c for c in st["shadow_candidates"]
                    if isinstance(c, dict) and (c.get("id") == target or c.get("name") == target)
                ),
                None,
            )
            if cand is None:
                return {"ok": False, "status": "refused", "reason": "candidate_not_found", "target": target}
            cur_stage = str(cand.get("stage") or cand.get("status") or "shadow").strip().lower()
            if cur_stage == "active":
                return {
                    "ok": True,
                    "status": "already_active",
                    "id": cand["id"],
                    "name": cand["name"],
                    "stage": "active",
                }
            cand_copy = dict(cand)

        has_ext = bool(cand_copy.get("has_external_signal", True))
        threshold = max(1, int(cand_copy.get("promotion_threshold") or DEFAULT_ADOPTION_THRESHOLD))
        all_entries = self.life.experience.entries()

        if is_owner_confirm:
            promoted_by = "owner"
        else:
            if not has_ext:
                return {
                    "ok": False,
                    "status": "refused",
                    "reason": "requires_owner_confirmation",
                    "id": cand_copy["id"],
                    "name": cand_copy["name"],
                    "stage": cur_stage,
                }
            # A3 defense-in-depth: re-verify every stored adoption strictly against on-disk
            # ExperienceStream (strict action_id+seq co-match, goal_completion classification,
            # live candidate action match, and unique canonical on-disk row identity!).
            verified_ids: set[str] = set()
            verified_row_keys: set[tuple[int, str]] = set()
            verified_seqs: set[int] = set()
            verified_aids: set[str] = set()
            for ad in cand_copy.get("adoptions") or ():
                if not isinstance(ad, dict) or not ad.get("host_verified"):
                    continue
                if str(ad.get("signal_kind") or "").strip().lower() != "goal_completion":
                    continue
                ev_id = str(ad.get("source_event_id") or "").strip()
                if not ev_id or ev_id in verified_ids:
                    continue
                disk_row, _ = _resolve_verified_action_row(
                    all_entries,
                    action_id=str(ad.get("action_id") or "").strip() or None,
                    action_seq=ad.get("seq") if isinstance(ad.get("seq"), int) else None,
                )
                if disk_row is None or disk_row.get("kind") != "self_action" or disk_row.get("actor") != "self":
                    continue
                if disk_row.get("status") != "completed":
                    continue
                if classify_action_signal(disk_row) != "goal_completion":
                    continue
                is_match, _ = _action_matches_candidate(disk_row, cand_copy)
                if not is_match:
                    continue
                r_seq = int(disk_row["seq"])
                r_aid = str(disk_row.get("action_id") or "").strip()
                r_key = (r_seq, r_aid)
                if r_key in verified_row_keys or r_seq in verified_seqs or (r_aid and r_aid in verified_aids):
                    continue
                verified_ids.add(ev_id)
                verified_row_keys.add(r_key)
                verified_seqs.add(r_seq)
                if r_aid:
                    verified_aids.add(r_aid)
            if len(verified_row_keys) < threshold:
                return {
                    "ok": False,
                    "status": "refused",
                    "reason": "insufficient_goal_bound_adoptions",
                    "id": cand_copy["id"],
                    "name": cand_copy["name"],
                    "stage": cur_stage,
                    "adoption_count": len(verified_row_keys),
                    "required": threshold,
                }
            promoted_by = "goal_completion"

        # Compile candidate spec into live Behavior Tree with active stage & origin provenance.
        spec = dict(cand_copy.get("spec") or {})
        node_name = str(spec.get("name") or cand_copy.get("name") or "").strip()
        op = str(cand_copy.get("op") or "add").strip().lower()
        seqs = [int(s) for s in (cand_copy.get("source_event_seqs") or ()) if isinstance(s, int) and s > 0]
        prov_vis, prov_room = _derive_provenance_audience(all_entries, seqs)
        now_ts = float(self.life.clock())
        origin_meta = {
            "by": "owner" if promoted_by == "owner" else "agent",
            "promoted_from": str(cand_copy["id"]),
            "promoted_by": promoted_by,
            "source_event_seqs": seqs,
            "provenance_visibility": prov_vis,
            **({"provenance_source_room": prov_room} if prov_room else {}),
            "promoted_at": now_ts,
        }
        skills_map = {s["name"]: s for s in self.life.learning.skills()}
        existing_node = self.life.tree.node(node_name) if node_name else None
        if existing_node is not None and str(existing_node.get("stage") or "active") in ("proposed", "shadow"):
            tree_res = self.life.tree.evolve(
                authority="owner" if promoted_by == "owner" else "own",
                op="edit",
                name=node_name,
                about=spec.get("about"),
                when=spec.get("when"),
                do=spec.get("do"),
                kind=spec.get("kind"),
                policy=spec.get("policy"),
                decorator=spec.get("decorator"),
                stage="active",
                l4_verified_promotion=True,
                skills=skills_map,
                places=self.life.places,
                origin=origin_meta,
            )
        else:
            tree_res = self.life.tree.evolve(
                authority="owner" if promoted_by == "owner" else "own",
                op=op,
                name=node_name,
                when=spec.get("when"),
                do=spec.get("do"),
                parent=spec.get("parent"),
                under=spec.get("under"),
                before=spec.get("before"),
                after=spec.get("after"),
                order=spec.get("order"),
                target=spec.get("target"),
                about=spec.get("about") or cand_copy.get("about") or node_name,
                kind=spec.get("kind"),
                policy=spec.get("policy"),
                decorator=spec.get("decorator"),
                stage="active",
                l4_verified_promotion=True,
                ops=spec.get("ops"),
                skills=skills_map,
                places=self.life.places,
                origin=origin_meta,
            )

        if node_name:
            self.life.tree.mark_promoted_provenance(
                node_name,
                promoted_from=str(cand_copy["id"]),
                promoted_by=promoted_by,
                source_event_seqs=seqs,
                visibility=prov_vis,
                source_room=prov_room,
            )

        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            for c in st["shadow_candidates"]:
                if isinstance(c, dict) and c.get("id") == cand_copy["id"]:
                    c["stage"] = "active"
                    c["status"] = "active"
                    c["promoted_by"] = promoted_by
                    c["promoted_at"] = now_ts
                    c["provenance_visibility"] = prov_vis
                    if prov_room:
                        c["provenance_source_room"] = prov_room
                    c["first_fire_reported"] = False
                    c.pop("awaiting_owner_confirmation", None)
                    break
            self._write_state_unlocked(st)

        self._record_maintenance_ledger(
            chat=chat,
            skill="builtin.evolve_tree",
            status="completed",
            outcome=f"promoted shadow habit {node_name!r} ({cand_copy['id']}) -> active via {promoted_by}",
            source_event_seqs=seqs or None,
            branch="tree_evolution",
        )
        return {
            "ok": True,
            "status": "promoted",
            "id": cand_copy["id"],
            "name": node_name,
            "stage": "active",
            "promoted_by": promoted_by,
            "source_event_seqs": seqs,
            "node": tree_res,
        }

    def mark_candidate_first_fire_reported(self, promoted_from: str) -> None:
        """Record that a promoted shadow habit's first-fire provenance has been emitted (I5)."""
        cid = str(promoted_from or "").strip()
        if not cid:
            return
        with self._lock, file_lock(self._lock_path):
            st = self._read_state_unlocked()
            changed = False
            for c in st["shadow_candidates"]:
                if isinstance(c, dict) and c.get("id") == cid and not c.get("first_fire_reported"):
                    c["first_fire_reported"] = True
                    changed = True
                    break
            if changed:
                self._write_state_unlocked(st)
