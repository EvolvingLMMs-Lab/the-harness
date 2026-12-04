"""System 2 -> System 1 Policy Compiler and 0-LLM Decision Trace Recorder.

Records every autonomous wake decision into a bounded rolling JSONL trace
(`decision-trace.jsonl`, 0 LLM overhead) and compiles repeated, consistent System 2
decisions into governed Behavior Tree nodes under `learned_reactive` / `learned_proactive`,
gated by a 0-LLM historical Replay Precision Gate (>= 80% agreement, 0 negative feedback)
and `Tree.evolve(authority="own")`.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from harness.sdk import atomic_write
from . import places as places_module
from .reactions import EVIDENCE_RANK, FACTS, holds

DECISION_TRACE_MAX = 200
REPLAY_MIN_PRECISION = 0.80
SILENT_MIN_MATCHES = 3
SILENT_MIN_RATE = 0.80
SKILL_MIN_MATCHES = 2


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(text or "").lower()).strip("_")[:48] or "rule"


class DecisionTrace:
    """Bounded rolling JSONL log of autonomous wake decisions (0 LLM cost)."""

    def __init__(self, directory: Path, max_entries: int = DECISION_TRACE_MAX):
        self.path = Path(directory) / "decision-trace.jsonl"
        self.max_entries = int(max_entries)
        self._lock = threading.RLock()

    def read(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.path.is_file():
                return []
            rows: list[dict[str, Any]] = []
            try:
                for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        rows.append(obj)
            except OSError:
                return []
            return rows

    def _write_all(self, rows: list[dict[str, Any]]) -> None:
        trimmed = rows[-self.max_entries:]
        payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in trimmed)
        atomic_write(self.path, payload)

    def append(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            rows = self.read()
            raw_data = record.get("data")
            safe_data = (
                {str(k): v for k, v in list(raw_data.items())[:20]
                 if isinstance(v, (str, int, float, bool)) and len(str(v)) <= 160}
                if isinstance(raw_data, dict) else {}
            )
            row = {
                "time": float(record.get("time") or time.time()),
                "chat": str(record.get("chat") or "main"),
                "place": record.get("place"),
                "place_kind": record.get("place_kind"),
                "trigger_node": record.get("trigger_node"),
                "event_kind": record.get("event_kind"),
                "scope": record.get("scope") or "world",
                "addressed": bool(record.get("addressed", False)),
                "decision": str(record.get("decision") or "silent_done"),
                "skills_used": list(record.get("skills_used") or ()),
                "verbs_used": list(record.get("verbs_used") or ()),
                "feedback": record.get("feedback"),
                **({"data": safe_data} if safe_data else {}),
            }
            rows.append(row)
            self._write_all(rows)
            return row

    def record_feedback(self, chat: str, feedback: str) -> bool:
        """Attach owner feedback ('positive' | 'negative') to the most recent wake trace in `chat`."""
        if feedback not in ("positive", "negative"):
            raise ValueError("feedback must be 'positive' or 'negative'")
        with self._lock:
            rows = self.read()
            for row in reversed(rows):
                if row.get("chat") == chat:
                    row["feedback"] = feedback
                    self._write_all(rows)
                    return True
            return False


def _trace_to_view(row: dict[str, Any]) -> dict[str, Any]:
    event = {
        "kind": row.get("event_kind") or "",
        "scope": row.get("scope") or "world",
        "place": row.get("place"),
        "addressed": bool(row.get("addressed", False)),
        "data": dict(row["data"]) if isinstance(row.get("data"), dict) else {},
    }
    facts = {
        "asleep": False,
        "paused": False,
        "pace_ok": True,
        "proactive_mode": "on",
        "learning_mode": "on",
        "owner_active": False,
        "working_in": [],
    }
    return {"event": event, "facts": facts, "now": float(row.get("time") or 0.0)}


def replay_check(
    when: dict[str, Any],
    do: dict[str, Any] | None,
    traces: list[dict[str, Any]],
    *,
    min_precision: float = REPLAY_MIN_PRECISION,
) -> dict[str, Any]:
    """0-LLM historical Replay Precision Gate for compiled Behavior Tree candidates.

    Evaluates `(when, do)` over `traces` and verifies:
      1. Zero negative owner feedback on matched historical observations.
      2. Agreement precision >= `min_precision` whenever historical matches exist.
    """
    if not isinstance(when, dict) or not isinstance(do, dict):
        return {"ok": False, "matched": 0, "agreed": 0, "precision": 0.0,
                "negative_feedback": 0, "reason": "when and do must be dicts"}
    matched = 0
    agreed = 0
    negatives = 0
    for row in traces:
        try:
            if not holds(when, _trace_to_view(row)):
                continue
        except Exception:
            continue
        matched += 1
        fb = row.get("feedback")
        if fb == "negative":
            negatives += 1
            continue
        decision = row.get("decision")
        if "nothing" in do:
            if decision == "silent_done":
                agreed += 1
        elif "skill" in do:
            sname = do["skill"]
            if sname in (row.get("skills_used") or ()) or decision == "acted":
                agreed += 1
        elif "wake" in do or "remind" in do:
            if decision in ("replied", "acted"):
                agreed += 1
        else:
            agreed += 1
    if matched == 0:
        return {"ok": True, "matched": 0, "agreed": 0, "precision": 1.0,
                "negative_feedback": 0, "reason": "no conflicting historical traces"}
    precision = round(agreed / matched, 4)
    if negatives > 0:
        return {"ok": False, "matched": matched, "agreed": agreed, "precision": precision,
                "negative_feedback": negatives,
                "reason": f"{negatives} matched historical trace(s) had negative owner feedback"}
    if precision < min_precision:
        return {"ok": False, "matched": matched, "agreed": agreed, "precision": precision,
                "negative_feedback": 0,
                "reason": f"replay precision {precision:.0%} below gate {min_precision:.0%} ({agreed}/{matched})"}
    return {"ok": True, "matched": matched, "agreed": agreed, "precision": precision,
            "negative_feedback": 0, "reason": f"replay gate passed ({agreed}/{matched}, {precision:.0%})"}


class PolicyCompiler:
    """Compiles repeated System 2 decisions into governed System 1 Behavior Tree nodes."""

    def __init__(self, life):
        self.life = life
        self.identity = life.identity
        self.trace = DecisionTrace(self.identity.directory)

    def live_vocabulary(self) -> dict[str, Any]:
        """Exact live schema injected into background review & dreaming prompts so the model
        never hallucinates unknown facts, places, event kinds, or skill names."""
        traces = self.trace.read()
        observed_events = sorted({str(r.get("event_kind")) for r in traces if r.get("event_kind")})[-30:]
        places_info = [
            {
                "id": p.id,
                "kind": p.kind,
                "proactive": places_module.proactive(self.identity, p.row),
            }
            for p in self.life.places.values()
        ]
        skills_info = [
            {
                "name": s["name"],
                "evidence": s.get("evidence"),
                "description": (s.get("description") or "")[:120],
            }
            for s in self.life.learning.skills()
            if not s.get("archived")
        ]
        soul_path = self.identity.directory / "SOUL.md"
        soul = ""
        if soul_path.is_file():
            try:
                soul = soul_path.read_text(encoding="utf-8", errors="replace").strip()[:2000]
            except OSError:
                soul = ""
        return {
            "facts": list(FACTS),
            "places": places_info,
            "observed_events": observed_events,
            "skills": skills_info,
            "soul": soul,
            "tree": self.life.tree.describe(),
        }

    def admit_candidate(
        self,
        *,
        name: str,
        when: dict[str, Any] | None,
        do: dict[str, Any] | None,
        under: str | None = None,
        parent: str | None = None,
        before: str | None = None,
        after: str | None = None,
        about: str = "",
        kind: str | None = None,
        policy: str | None = None,
        decorator: dict[str, Any] | None = None,
        origin_chat: str = "main",
        require_matches: int = 0,
    ) -> dict[str, Any]:
        """Validate and admit a candidate via `Tree.evolve(authority='own')`, respecting
        learning.mode (off/frozen/review_first/on). Structural composites (`selector`/`sequence`/
        `parallel`), `inject` leaves, and open `action` nodes bypass historical event
        `replay_check` cleanly."""
        mode = self.life.learning.mode()
        if mode in ("frozen", "off"):
            return {"ok": False, "reason": f"learning mode is {mode}"}
        eff_parent = parent if parent is not None else under
        is_structural_or_context = (
            kind in ("selector", "sequence", "parallel")
            or eff_parent == "root"
            or (isinstance(do, dict) and "inject" in do)
            or (isinstance(when, dict) and "action" in when)
            or do is None
        )
        gate: dict[str, Any] = {"ok": True, "matched": 0, "agreed": 0, "precision": 1.0, "reason": "structural/context node"}
        if not is_structural_or_context:
            traces = self.trace.read()
            gate = replay_check(when or {}, do or {}, traces)
            if not gate["ok"]:
                return {"ok": False, "reason": gate["reason"], "replay": gate}
            eff_min = max(require_matches, 1) if (isinstance(do, dict) and "nothing" in do and traces) else require_matches
            if eff_min > 0 and gate["matched"] < eff_min:
                return {"ok": False, "reason": f"insufficient replay matches ({gate['matched']} < {eff_min})",
                        "replay": gate}
        skills_map = {r["name"]: r for r in self.life.learning.skills()}
        places_map = {pid: {"kind": p.kind} for pid, p in self.life.places.items()}
        try:
            row = self.life.tree.evolve(
                authority="own",
                op="add",
                name=name,
                when=when,
                do=do,
                parent=eff_parent,
                before=before,
                after=after,
                about=about,
                kind=kind,
                policy=policy,
                decorator=decorator,
                skills=skills_map,
                places=places_map,
                origin={"chat": origin_chat, "time": self.life.clock(), "compiler": "policy_compiler", "replay": gate},
            )
        except (ValueError, TypeError) as error:
            return {"ok": False, "reason": str(error), "replay": gate}
        if mode == "review_first":
            self.life.tree.enable(row["name"], False)
        self.life.chats.record(
            origin_chat,
            "learned",
            kind="reaction",
            name=row["name"],
            evidence=row.get("evidence", "proposed"),
            under=row.get("parent"),
            op="add",
            replay_precision=gate["precision"],
            replay_matched=gate["matched"],
        )
        return {"ok": True, "node": row, "replay": gate}

    def _internal(self, kind: str, rows=()) -> bool:
        return kind in self.life._INTERNAL_KINDS or any(r.get("scope") == "internal" for r in rows)

    def _drop_internal_mutes(self) -> None:
        """Remove silence filters compiled earlier for the agent's own internal events."""
        for node in list(self.life.tree.data.get("nodes", ())):
            if (
                (node.get("origin") or {}).get("compiler") == "policy_compiler"
                and (node.get("do") or {}).get("nothing")
                and self._internal(str((node.get("when") or {}).get("event") or ""))
            ):
                try:
                    self.life.tree.evolve(authority="own", op="remove", name=node["name"])
                except (ValueError, TypeError):
                    continue

    def distill(self) -> dict[str, Any]:
        """0-LLM deterministic distillation of `decision-trace.jsonl` during idle consolidation:
        1. Silent filter compilation: same (place, event_kind) woken >= 3 times with >= 80%
           `silent_done` and 0 negative feedback -> compile `{"nothing": True}` under `awake_own`
           before `paced_own`.
        2. Skill takeover compilation: eligible skill invoked & succeeded >= 2 times on the same
           (place, event_kind) -> compile `{"skill": s}` under `awake_own` before `paced_own`."""
        from .tree_git import SEED_NODE_NAMES

        mode = self.life.learning.mode()
        if mode in ("frozen", "off"):
            return {"frozen": True, "compiled": [], "rejected": []}
        self._drop_internal_mutes()
        traces = self.trace.read()
        if not traces:
            return {"compiled": [], "rejected": []}

        # Group non-addressed autonomous wake traces by (place, event_kind)
        groups: dict[tuple[str | None, str], list[dict[str, Any]]] = {}
        for row in traces:
            ev_kind = str(row.get("event_kind") or "").strip()
            if not ev_kind or row.get("addressed"):
                continue
            groups.setdefault((row.get("place"), ev_kind), []).append(row)

        existing_whens = [
            n.get("when")
            for n in self.life.tree.data.get("nodes", ())
            if n.get("invariant") == "soft" and n.get("name") not in SEED_NODE_NAMES
        ]
        skills_by_name = {r["name"]: r for r in self.life.learning.skills() if not r.get("archived")}
        compiled: list[str] = []
        rejected: list[dict[str, Any]] = []
        before_target = "paced_own" if self.life.tree.node("paced_own") is not None else None

        for (place_id, ev_kind), rows in sorted(groups.items(), key=lambda kv: (str(kv[0][0] or ""), kv[0][1])):
            when: dict[str, Any] = {"event": ev_kind}
            if place_id:
                when["place"] = place_id
            if when in existing_whens:
                continue

            # Pattern 1: Repeated silence -> 0-LLM nothing filter. Only for the world: an own thread of
            # thought, a due intention or a calendar entry that ended quietly is no noise to mute.
            if len(rows) >= SILENT_MIN_MATCHES and not self._internal(ev_kind, rows):
                silent = sum(1 for r in rows if r.get("decision") == "silent_done")
                negatives = sum(1 for r in rows if r.get("feedback") == "negative")
                if negatives == 0 and silent / len(rows) >= SILENT_MIN_RATE:
                    base_name = _slug(f"mute_{place_id or 'world'}_{ev_kind}")
                    name = base_name
                    if self.life.tree.node(name) is not None:
                        continue
                    res = self.admit_candidate(
                        name=name,
                        when=when,
                        do={"nothing": True},
                        parent="awake_own",
                        before=before_target,
                        about=f"compiled silence filter for {ev_kind}" + (f" in {place_id}" if place_id else ""),
                        require_matches=SILENT_MIN_MATCHES,
                    )
                    if res["ok"]:
                        compiled.append(name)
                        existing_whens.append(when)
                    else:
                        rejected.append({"name": name, "reason": res["reason"]})
                    continue

            # Pattern 2: Repeated eligible skill execution -> 0-LLM skill reflex
            skill_counts: dict[str, int] = {}
            for r in rows:
                if r.get("feedback") == "negative":
                    continue
                for sname in r.get("skills_used") or ():
                    if sname in skills_by_name:
                        skill_counts[sname] = skill_counts.get(sname, 0) + 1
            for sname, count in sorted(skill_counts.items(), key=lambda kv: -kv[1]):
                if count < SKILL_MIN_MATCHES:
                    continue
                srow = skills_by_name[sname]
                ev_level = srow.get("evidence", "proposed")
                if EVIDENCE_RANK.get(ev_level, 0) < EVIDENCE_RANK["own_test"]:
                    continue
                name = _slug(f"auto_{sname}_{place_id or 'world'}")
                if self.life.tree.node(name) is not None:
                    continue
                res = self.admit_candidate(
                    name=name,
                    when=when,
                    do={"skill": sname},
                    parent="awake_own",
                    before=before_target,
                    about=f"compiled skill reflex {sname} for {ev_kind}" + (f" in {place_id}" if place_id else ""),
                    require_matches=SKILL_MIN_MATCHES,
                )
                if res["ok"]:
                    compiled.append(name)
                    existing_whens.append(when)
                    break
                rejected.append({"name": name, "reason": res["reason"]})

        return {"compiled": compiled, "rejected": rejected}
