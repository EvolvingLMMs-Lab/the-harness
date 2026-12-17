"""Zero-coupling pluggable event-subscribed Micro-Parts for the agent Behavior Tree.

Design grounded in:
- Modular AI (Goldilocks-sized considerations & Blackboard interface)
- Caves of Qud Parts & cascading event dispatch (`want_event` / `handle` / veto)
- Dwarf Fortress orthogonal underlying fields (no scripted domain storylines)

Safety & architecture invariants:
- Pure stdlib Python 3.11; zero hidden timers; zero prompt scripts.
- Every Micro-Part is independently hot-pluggable, JSON-configurable, and
  stateless outside explicit Blackboard keys it writes.
- Micro-Parts NEVER weaken or bypass L4 safety, privacy, or approval walls:
  they only score, veto impulsive actions within authorized scope, prefer
  quiet/non-intrusive traces, or surface objective factual evidence cards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PartEvent:
    """Typed event dispatched across plugged Micro-Parts."""

    kind: str
    now: float
    place: str | None = None
    chat: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PartDecision:
    """Single Micro-Part contribution for a dispatched event."""

    score_delta: float = 0.0
    veto: bool = False
    veto_reason: str = ""
    prefer_action: str | None = None
    context_cards: tuple[str, ...] = ()
    state_updates: dict[str, Any] = field(default_factory=dict)


@dataclass
class BusResult:
    """Aggregated, transparent result from all matching Micro-Parts."""

    event_kind: str
    score_delta: float = 0.0
    vetoed: bool = False
    veto_reasons: list[str] = field(default_factory=list)
    preferred_actions: list[str] = field(default_factory=list)
    context_cards: list[str] = field(default_factory=list)
    contributions: list[dict[str, Any]] = field(default_factory=list)


class MicroPart:
    """Base interface for an encapsulated, hot-pluggable behavioral Micro-Part."""

    part_type: str = "base"
    subscribed_events: frozenset[str] = frozenset()

    def __init__(self, *, name: str | None = None, enabled: bool = True, params: dict[str, Any] | None = None):
        self.name = str(name or self.part_type).strip()
        self.enabled = bool(enabled)
        self.params: dict[str, Any] = dict(self.default_params())
        if isinstance(params, dict):
            self.params.update(params)

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return {}

    def want_event(self, event_kind: str) -> bool:
        return bool(self.enabled) and event_kind in self.subscribed_events

    def handle(self, event: PartEvent, blackboard: dict[str, Any]) -> PartDecision:
        return PartDecision()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": self.part_type,
            "enabled": bool(self.enabled),
            "params": dict(self.params),
        }


def _utc_day(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")


class SocialRestraintPart(MicroPart):
    """Prevents unsolicited message bursts via per-place cooldown and daily cap.

    Within cooldown or above the daily unsolicited ceiling, vetoes impulsive
    group/proactive speech and prefers a quiet board trace or zero-LLM silence.
    Never blocks direct replies to owner/addressed turns.
    """

    part_type = "social_restraint"
    subscribed_events = frozenset({
        "before_unsolicited_speak",
        "after_speak",
        "peer.artifact",
        "ambient.world",
    })

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return {
            "cooldown_seconds": 2400.0,
            "max_daily_unsolicited": 3,
            "prefer_quiet_trace": True,
        }

    def handle(self, event: PartEvent, blackboard: dict[str, Any]) -> PartDecision:
        scope = str(event.place or event.chat or "global")
        state = dict(blackboard.get("social_restraint") or {})
        rec = dict(state.get(scope) or {})
        day = _utc_day(event.now)
        if rec.get("day") != day:
            rec["day"] = day
            rec["daily_unsolicited"] = 0

        if event.kind == "after_speak":
            rec["last_speak_at"] = float(event.now)
            if event.data.get("unsolicited"):
                rec["daily_unsolicited"] = int(rec.get("daily_unsolicited") or 0) + 1
            state[scope] = rec
            return PartDecision(state_updates={"social_restraint": state})

        cooldown = max(0.0, float(self.params.get("cooldown_seconds", 2400.0)))
        max_daily = max(0, int(self.params.get("max_daily_unsolicited", 3)))
        prefer_trace = bool(self.params.get("prefer_quiet_trace", True))
        last_at = rec.get("last_speak_at")
        daily_cnt = int(rec.get("daily_unsolicited") or 0)

        if event.kind == "before_unsolicited_speak":
            if event.data.get("addressed") or event.data.get("urgent") or event.data.get("direct_owner"):
                return PartDecision()
            if daily_cnt >= max_daily:
                return PartDecision(
                    score_delta=-0.95,
                    veto=True,
                    veto_reason=f"daily unsolicited limit reached ({daily_cnt}/{max_daily})",
                    prefer_action="quiet_trace_or_silence" if prefer_trace else "silence",
                )
            if isinstance(last_at, (int, float)) and cooldown > 0.0:
                elapsed = max(0.0, float(event.now) - float(last_at))
                if elapsed < cooldown:
                    rem = int(round(cooldown - elapsed))
                    return PartDecision(
                        score_delta=-0.85 * (1.0 - elapsed / cooldown),
                        veto=True,
                        veto_reason=f"social cooldown active ({rem}s remaining)",
                        prefer_action="quiet_trace_or_silence" if prefer_trace else "silence",
                    )
            return PartDecision()

        # On ambient peer/world events, gently favor quiet non-intrusive traces over interrupting.
        if prefer_trace and isinstance(last_at, (int, float)) and cooldown > 0.0:
            elapsed = max(0.0, float(event.now) - float(last_at))
            if elapsed < cooldown:
                return PartDecision(score_delta=-0.25, prefer_action="quiet_trace")
        return PartDecision()


class FocusHysteresisPart(MicroPart):
    """Applies focus inertia so low-salience noise does not cause context thrashing.

    Owner messages and urgent signals are never vetoed.
    """

    part_type = "focus_hysteresis"
    subscribed_events = frozenset({
        "focus.start",
        "focus.complete",
        "before_interrupt",
    })

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return {
            "hysteresis_margin": 0.28,
            "max_hold_seconds": 1800.0,
        }

    def handle(self, event: PartEvent, blackboard: dict[str, Any]) -> PartDecision:
        if event.kind == "focus.start":
            max_hold = max(60.0, float(self.params.get("max_hold_seconds", 1800.0)))
            focus = {
                "topic": str(event.data.get("topic") or "active_thread"),
                "salience": float(event.data.get("salience", 0.5)),
                "started_at": float(event.now),
                "hold_until": float(event.now) + max_hold,
            }
            return PartDecision(state_updates={"active_focus": focus})

        if event.kind == "focus.complete":
            return PartDecision(state_updates={"active_focus": None})

        # before_interrupt
        if event.data.get("urgent") or event.data.get("from_owner"):
            return PartDecision()
        active = blackboard.get("active_focus")
        if not isinstance(active, dict):
            return PartDecision()
        if float(event.now) >= float(active.get("hold_until") or 0.0):
            return PartDecision(state_updates={"active_focus": None})

        margin = max(0.0, float(self.params.get("hysteresis_margin", 0.28)))
        inc_salience = float(event.data.get("salience", 0.0))
        needed = float(active.get("salience", 0.5)) + margin
        if inc_salience < needed:
            return PartDecision(
                score_delta=-margin,
                veto=True,
                veto_reason=f"focus hysteresis active on {active.get('topic')!r} ({inc_salience:.2f} < {needed:.2f})",
                prefer_action="continue_focus",
            )
        return PartDecision()


class CuriosityCarryoverPart(MicroPart):
    """Persists unfinished personal notes across turns and resurfaces them during quiet idle."""

    part_type = "curiosity_carryover"
    subscribed_events = frozenset({
        "curiosity.note",
        "curiosity.revisited",
        "idle.tick",
    })

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return {
            "min_age_seconds": 1800.0,
            "max_revisits": 2,
            "max_notes": 16,
            "curiosity_boost": 0.35,
            "min_energy": 0.35,
        }

    def handle(self, event: PartEvent, blackboard: dict[str, Any]) -> PartDecision:
        notes = [dict(n) for n in (blackboard.get("curiosity_notes") or ()) if isinstance(n, dict)]
        max_notes = max(1, int(self.params.get("max_notes", 16)))

        if event.kind == "curiosity.note":
            topic = str(event.data.get("topic") or "").strip()
            note = str(event.data.get("note") or "").strip()
            if not topic and not note:
                return PartDecision()
            nid = str(event.data.get("id") or f"note-{int(event.now)}-{len(notes) + 1}")
            notes = [n for n in notes if n.get("id") != nid]
            notes.append({
                "id": nid,
                "topic": topic or note[:48],
                "note": note or topic,
                "recorded_at": float(event.now),
                "revisits": 0,
            })
            notes = notes[-max_notes:]
            return PartDecision(state_updates={"curiosity_notes": notes})

        if event.kind == "curiosity.revisited":
            nid = str(event.data.get("id") or "").strip()
            if not nid:
                return PartDecision()
            for n in notes:
                if n.get("id") == nid:
                    n["revisits"] = int(n.get("revisits") or 0) + 1
                    n["last_revisited_at"] = float(event.now)
            return PartDecision(state_updates={"curiosity_notes": notes})

        # idle.tick: surface one aged, unexhausted personal thread at zero LLM cost until chosen
        if event.data.get("has_pending_work"):
            return PartDecision()
        energy = float(event.data.get("energy", 1.0))
        min_energy = float(self.params.get("min_energy", 0.35))
        if energy < min_energy:
            return PartDecision()
        min_age = max(0.0, float(self.params.get("min_age_seconds", 1800.0)))
        max_revisits = max(1, int(self.params.get("max_revisits", 2)))
        boost = float(self.params.get("curiosity_boost", 0.35))

        eligible = [
            n for n in notes
            if int(n.get("revisits") or 0) < max_revisits
            and (float(event.now) - float(n.get("recorded_at") or 0.0)) >= min_age
        ]
        if not eligible:
            return PartDecision()
        # Pick least-revisited, oldest-waiting thread first for organic carryover
        chosen = min(eligible, key=lambda n: (int(n.get("revisits") or 0), float(n.get("recorded_at") or 0.0)))
        card = f"Unfinished personal note [{chosen['id']}]: {chosen['topic']} — {chosen['note']}"
        return PartDecision(
            score_delta=boost,
            prefer_action="quiet_explore",
            context_cards=(card,),
        )


class EvidencePoisePart(MicroPart):
    """Attaches objective factual evidence cards before replying to a factual contradiction/challenge.

    Never scripts tone or apologetic templates; only grounds the reply in verified facts.
    """

    part_type = "evidence_poise"
    subscribed_events = frozenset({
        "before_reply_challenge",
        "owner.message",
    })

    @classmethod
    def default_params(cls) -> dict[str, Any]:
        return {
            "max_cards": 3,
        }

    def handle(self, event: PartEvent, blackboard: dict[str, Any]) -> PartDecision:
        if not event.data.get("challenge_detected"):
            return PartDecision()
        verified = event.data.get("verified_facts") or ()
        if isinstance(verified, str):
            verified = [verified]
        max_cards = max(1, int(self.params.get("max_cards", 3)))
        cleaned = [str(f).strip() for f in verified if str(f).strip()][:max_cards]
        if not cleaned:
            return PartDecision()
        cards = tuple(f"Verified fact: {item}" for item in cleaned)
        return PartDecision(
            score_delta=0.25,
            prefer_action="poised_reply",
            context_cards=cards,
        )


PART_REGISTRY: dict[str, type[MicroPart]] = {
    SocialRestraintPart.part_type: SocialRestraintPart,
    FocusHysteresisPart.part_type: FocusHysteresisPart,
    CuriosityCarryoverPart.part_type: CuriosityCarryoverPart,
    EvidencePoisePart.part_type: EvidencePoisePart,
}


def build_default_parts() -> list[MicroPart]:
    """Instantiate the 4 core empirically validated Micro-Parts with neutral defaults."""
    return [
        SocialRestraintPart(),
        FocusHysteresisPart(),
        CuriosityCarryoverPart(),
        EvidencePoisePart(),
    ]


class PartBus:
    """Hot-pluggable registry and event dispatcher for agent Micro-Parts."""

    def __init__(self, parts: list[MicroPart] | None = None, *, path: Path | None = None):
        self._parts: dict[str, MicroPart] = {}
        self.path = Path(path) if path is not None else None
        for p in (parts or ()):
            self.plug(p)

    def plug(self, part: MicroPart) -> None:
        self._parts[part.name] = part

    def unplug(self, name: str) -> bool:
        return self._parts.pop(str(name), None) is not None

    def get(self, name: str) -> MicroPart | None:
        return self._parts.get(str(name))

    def set_enabled(self, name: str, enabled: bool) -> bool:
        part = self._parts.get(str(name))
        if part is None:
            return False
        part.enabled = bool(enabled)
        return True

    def configure(self, name: str, **params: Any) -> bool:
        part = self._parts.get(str(name))
        if part is None:
            return False
        part.params.update(params)
        return True

    def list_parts(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self._parts.values()]

    def dispatch(self, event: PartEvent, blackboard: dict[str, Any]) -> BusResult:
        res = BusResult(event_kind=event.kind)
        for part in self._parts.values():
            if not part.want_event(event.kind):
                continue
            dec = part.handle(event, blackboard)
            if dec.state_updates:
                blackboard.update(dec.state_updates)
            res.score_delta += float(dec.score_delta)
            if dec.veto:
                res.vetoed = True
                if dec.veto_reason:
                    res.veto_reasons.append(f"{part.name}: {dec.veto_reason}")
            if dec.prefer_action and dec.prefer_action not in res.preferred_actions:
                res.preferred_actions.append(dec.prefer_action)
            for card in dec.context_cards:
                if card and card not in res.context_cards:
                    res.context_cards.append(card)
            if dec.score_delta or dec.veto or dec.prefer_action or dec.context_cards or dec.state_updates:
                res.contributions.append({
                    "part": part.name,
                    "score_delta": round(float(dec.score_delta), 4),
                    "veto": bool(dec.veto),
                    "prefer_action": dec.prefer_action,
                    "cards": len(dec.context_cards),
                })
        return res

    def to_config(self) -> dict[str, Any]:
        return {
            "version": 1,
            "parts": self.list_parts(),
        }

    @classmethod
    def from_config(cls, data: dict[str, Any] | None, *, path: Path | None = None) -> "PartBus":
        bus = cls(path=path)
        if not isinstance(data, dict):
            return bus
        for row in (data.get("parts") or ()):
            if not isinstance(row, dict):
                continue
            ptype = str(row.get("type") or row.get("name") or "").strip()
            part_cls = PART_REGISTRY.get(ptype)
            if part_cls is None:
                continue
            bus.plug(part_cls(
                name=str(row.get("name") or ptype),
                enabled=bool(row.get("enabled", True)),
                params=row.get("params") if isinstance(row.get("params"), dict) else None,
            ))
        return bus

    def save(self, path: Path | None = None) -> Path:
        target = Path(path or self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_config(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.path = target
        return target

    @classmethod
    def load(cls, path: Path, *, default_parts: bool = False) -> "PartBus":
        p = Path(path)
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                return cls.from_config(raw, path=p)
            except (OSError, ValueError):
                pass
        return cls(parts=build_default_parts() if default_parts else [], path=p)
