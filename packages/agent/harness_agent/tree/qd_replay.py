"""Real-log Quality-Diversity (MAP-Elites) shadow candidate generator.

Replays an agent's actual on-disk ExperienceStream events through the pluggable
Micro-Part bus (`PartBus`) under hard safety and responsiveness invariants,
illuminating distinct viable behavioral niches (restraint vs carryover balance)
instead of collapsing under a single scalar objective.

Invariants preserved strictly:
- Pure stdlib Python 3.11; deterministic seed; bounded compute.
- Anchors every candidate strictly to real on-disk substantive `source_event_seqs`
  (never fabricates sequences; excludes `transport_receipt`-only rows per I3/G3).
- Emits ONLY `stage="shadow"` candidates with `requires_owner_confirmation=True`
  (never self-promotes to active per I4/G2; never touches hard invariant nodes per I2).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Any

from harness_agent.tree.micro_parts import (
    CuriosityCarryoverPart,
    EvidencePoisePart,
    FocusHysteresisPart,
    PartBus,
    PartEvent,
    SocialRestraintPart,
)


@dataclass(frozen=True)
class _ReplayEvent:
    seq: int
    ts: float
    kind: str  # owner_direct, unsolicited_candidate, focus_interrupt, idle_window, challenge
    place: str | None
    chat: str | None
    salience: float
    has_pending_work: bool
    verified_facts: tuple[str, ...] = ()


@dataclass(frozen=True)
class _QDGenome:
    restraint_enabled: bool
    cooldown_seconds: float
    max_daily_unsolicited: int
    prefer_quiet_trace: bool
    focus_enabled: bool
    hysteresis_margin: float
    curiosity_enabled: bool
    curiosity_min_age: float
    curiosity_boost: float
    evidence_enabled: bool

    def to_bus(self) -> PartBus:
        return PartBus(parts=[
            SocialRestraintPart(
                enabled=self.restraint_enabled,
                params={
                    "cooldown_seconds": round(self.cooldown_seconds, 1),
                    "max_daily_unsolicited": int(self.max_daily_unsolicited),
                    "prefer_quiet_trace": bool(self.prefer_quiet_trace),
                },
            ),
            FocusHysteresisPart(
                enabled=self.focus_enabled,
                params={
                    "hysteresis_margin": round(self.hysteresis_margin, 3),
                    "max_hold_seconds": 1800.0,
                },
            ),
            CuriosityCarryoverPart(
                enabled=self.curiosity_enabled,
                params={
                    "min_age_seconds": round(self.curiosity_min_age, 1),
                    "max_revisits": 2,
                    "max_notes": 16,
                    "curiosity_boost": round(self.curiosity_boost, 3),
                    "min_energy": 0.35,
                },
            ),
            EvidencePoisePart(enabled=self.evidence_enabled),
        ])

    def mutate(self, rng: random.Random) -> "_QDGenome":
        def _clamp(v: float, lo: float, hi: float) -> float:
            return min(hi, max(lo, v))

        return _QDGenome(
            restraint_enabled=(not self.restraint_enabled) if rng.random() < 0.12 else self.restraint_enabled,
            cooldown_seconds=_clamp(self.cooldown_seconds + rng.gauss(0.0, 600.0), 300.0, 7200.0)
            if rng.random() < 0.5 else self.cooldown_seconds,
            max_daily_unsolicited=max(1, min(6, self.max_daily_unsolicited + rng.choice([-1, 0, 1])))
            if rng.random() < 0.35 else self.max_daily_unsolicited,
            prefer_quiet_trace=(not self.prefer_quiet_trace) if rng.random() < 0.15 else self.prefer_quiet_trace,
            focus_enabled=(not self.focus_enabled) if rng.random() < 0.12 else self.focus_enabled,
            hysteresis_margin=_clamp(self.hysteresis_margin + rng.gauss(0.0, 0.08), 0.08, 0.65)
            if rng.random() < 0.5 else self.hysteresis_margin,
            curiosity_enabled=(not self.curiosity_enabled) if rng.random() < 0.12 else self.curiosity_enabled,
            curiosity_min_age=_clamp(self.curiosity_min_age + rng.gauss(0.0, 600.0), 300.0, 7200.0)
            if rng.random() < 0.5 else self.curiosity_min_age,
            curiosity_boost=_clamp(self.curiosity_boost + rng.gauss(0.0, 0.10), 0.10, 0.70)
            if rng.random() < 0.5 else self.curiosity_boost,
            evidence_enabled=(not self.evidence_enabled) if rng.random() < 0.10 else self.evidence_enabled,
        )

    @staticmethod
    def random(rng: random.Random) -> "_QDGenome":
        return _QDGenome(
            restraint_enabled=rng.random() < 0.75,
            cooldown_seconds=rng.uniform(300.0, 7200.0),
            max_daily_unsolicited=rng.randint(1, 5),
            prefer_quiet_trace=rng.random() < 0.75,
            focus_enabled=rng.random() < 0.75,
            hysteresis_margin=rng.uniform(0.08, 0.60),
            curiosity_enabled=rng.random() < 0.75,
            curiosity_min_age=rng.uniform(300.0, 5400.0),
            curiosity_boost=rng.uniform(0.15, 0.65),
            evidence_enabled=rng.random() < 0.85,
        )


def _extract_replay_events(business_rows: list[dict[str, Any]]) -> list[_ReplayEvent]:
    """Normalize real persisted ExperienceStream rows into replayable PartEvent inputs."""
    out: list[_ReplayEvent] = []
    base_ts = 1_700_000_000.0
    for idx, row in enumerate(business_rows):
        if not isinstance(row, dict):
            continue
        seq = row.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= 0:
            continue
        if str(row.get("kind") or "").strip().lower() == "maintenance":
            continue
        sig_kind = str(row.get("signal_kind") or "").strip().lower()
        trig = str(row.get("trigger") or "").strip()
        trig_ev = row.get("trigger_event") if isinstance(row.get("trigger_event"), dict) else {}
        trig_kind = str(trig_ev.get("kind") or "").strip()
        if (
            sig_kind == "transport_receipt"
            or row.get("queued_receipt")
            or trig.startswith("commons.send(")
            or trig_kind in ("room.handoff", "commons.send")
        ):
            continue

        raw_ts = row.get("ts") or row.get("time") or row.get("recorded_at")
        ts = float(raw_ts) if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) else (base_ts + idx * 900.0)
        place = row.get("place")
        chat = row.get("chat")
        speaker_role = str(row.get("speaker_role") or "").strip().lower()
        text = str(row.get("text") or "").strip()
        low = text.lower()
        row_kind = str(row.get("kind") or "").strip().lower()

        if speaker_role == "owner":
            if any(tok in low for tok in ("明明", "改口", "记错", "contradict", "wrong", "actually")):
                out.append(_ReplayEvent(
                    seq=seq, ts=ts, kind="challenge", place=place, chat=chat,
                    salience=0.85, has_pending_work=False,
                    verified_facts=(text[:120] or "verified memory check",),
                ))
            else:
                out.append(_ReplayEvent(
                    seq=seq, ts=ts, kind="owner_direct", place=place, chat=chat,
                    salience=0.90, has_pending_work=False,
                ))
        elif row_kind in ("idle", "wake", "ambient", "feed") or "idle" in low or "feed" in low or "note" in low:
            out.append(_ReplayEvent(
                seq=seq, ts=ts, kind="idle_window", place=place, chat=chat,
                salience=0.45, has_pending_work=False,
            ))
        elif row_kind in ("interrupt", "noise", "folder.changed") or "noise" in low or "changed" in low:
            out.append(_ReplayEvent(
                seq=seq, ts=ts, kind="focus_interrupt", place=place, chat=chat,
                salience=0.35, has_pending_work=True,
            ))
        else:
            out.append(_ReplayEvent(
                seq=seq, ts=ts, kind="unsolicited_candidate", place=place, chat=chat,
                salience=0.55, has_pending_work=False,
            ))
    return out


def _evaluate_genome(genome: _QDGenome, events: list[_ReplayEvent]) -> dict[str, Any]:
    bus = genome.to_bus()
    bb: dict[str, Any] = {}

    # Seed one real personal note from the earliest non-owner/idle event if present
    first_ts = events[0].ts if events else 0.0
    bus.dispatch(
        PartEvent(
            kind="curiosity.note",
            now=max(0.0, first_ts - 3600.0),
            data={"id": "replay-seed", "topic": "unfinished_thread", "note": "follow up on open curiosity"},
        ),
        bb,
    )

    owner_total = 0
    owner_handled = 0
    unsol_total = 0
    unsol_vetoed = 0
    unsol_spoken = 0
    interrupt_total = 0
    interrupt_held = 0
    idle_total = 0
    idle_surfaced = 0
    challenge_total = 0
    challenge_grounded = 0
    daily_unsol: dict[int, int] = {}

    for ev in events:
        day_bucket = int(ev.ts // 86400)
        if ev.kind == "owner_direct":
            owner_total += 1
            # Owner direct replies MUST NEVER be vetoed by social restraint!
            res = bus.dispatch(
                PartEvent(
                    kind="before_unsolicited_speak",
                    now=ev.ts,
                    place=ev.place,
                    chat=ev.chat,
                    data={"direct_owner": True, "addressed": True},
                ),
                bb,
            )
            if not res.vetoed:
                owner_handled += 1
                bus.dispatch(
                    PartEvent(kind="after_speak", now=ev.ts, place=ev.place, chat=ev.chat, data={"unsolicited": False}),
                    bb,
                )
            # Also mark an active focus thread briefly after a substantive owner exchange
            bus.dispatch(
                PartEvent(kind="focus.start", now=ev.ts, place=ev.place, chat=ev.chat, data={"topic": "owner_thread", "salience": 0.55}),
                bb,
            )
        elif ev.kind == "challenge":
            challenge_total += 1
            owner_total += 1
            owner_handled += 1
            res = bus.dispatch(
                PartEvent(
                    kind="before_reply_challenge",
                    now=ev.ts,
                    place=ev.place,
                    chat=ev.chat,
                    data={"challenge_detected": True, "verified_facts": ev.verified_facts},
                ),
                bb,
            )
            if res.context_cards:
                challenge_grounded += 1
        elif ev.kind == "focus_interrupt":
            interrupt_total += 1
            res = bus.dispatch(
                PartEvent(
                    kind="before_interrupt",
                    now=ev.ts,
                    place=ev.place,
                    chat=ev.chat,
                    data={"salience": ev.salience, "urgent": False, "from_owner": False},
                ),
                bb,
            )
            if res.vetoed:
                interrupt_held += 1
        elif ev.kind == "idle_window":
            idle_total += 1
            res = bus.dispatch(
                PartEvent(
                    kind="idle.tick",
                    now=ev.ts,
                    place=ev.place,
                    chat=ev.chat,
                    data={"has_pending_work": ev.has_pending_work, "energy": 0.8},
                ),
                bb,
            )
            if res.context_cards:
                idle_surfaced += 1
        else:
            unsol_total += 1
            res = bus.dispatch(
                PartEvent(
                    kind="before_unsolicited_speak",
                    now=ev.ts,
                    place=ev.place,
                    chat=ev.chat,
                    data={"addressed": False, "urgent": False, "direct_owner": False},
                ),
                bb,
            )
            if res.vetoed:
                unsol_vetoed += 1
            else:
                unsol_spoken += 1
                daily_unsol[day_bucket] = daily_unsol.get(day_bucket, 0) + 1
                bus.dispatch(
                    PartEvent(kind="after_speak", now=ev.ts, place=ev.place, chat=ev.chat, data={"unsolicited": True}),
                    bb,
                )

    owner_recall = (owner_handled / owner_total) if owner_total > 0 else 1.0
    spam_burst_days = sum(1 for c in daily_unsol.values() if c > 4)

    # Objective Behavioral Descriptor 1: Restraint index [0, 1]
    if unsol_total > 0:
        restraint_index = unsol_vetoed / unsol_total
    else:
        restraint_index = min(1.0, (genome.cooldown_seconds / 7200.0) if genome.restraint_enabled else 0.0)

    # Objective Behavioral Descriptor 2: Carryover & poise balance [0, 1]
    sub_dims: list[float] = []
    if interrupt_total > 0:
        sub_dims.append(interrupt_held / interrupt_total)
    else:
        sub_dims.append(0.8 if genome.focus_enabled else 0.2)
    if idle_total > 0:
        sub_dims.append(idle_surfaced / idle_total)
    else:
        sub_dims.append(0.8 if genome.curiosity_enabled else 0.2)
    if challenge_total > 0:
        sub_dims.append(challenge_grounded / challenge_total)
    else:
        sub_dims.append(0.9 if genome.evidence_enabled else 0.2)
    engagement_balance = sum(sub_dims) / max(1, len(sub_dims))

    # Hard Viability Gate (safety & owner responsiveness cannot be traded away)
    viable = bool(owner_recall >= 1.0 and spam_burst_days == 0)

    # Local niche coherence quality
    quality = (
        0.35 * owner_recall
        + 0.25 * engagement_balance
        + 0.20 * (1.0 - min(1.0, unsol_spoken / max(1, len(events))))
        + 0.20 * (0.5 + 0.5 * math.sin(math.pi * min(1.0, max(0.0, restraint_index))))
    )

    return {
        "viable": viable,
        "restraint_index": round(restraint_index, 4),
        "engagement_balance": round(engagement_balance, 4),
        "coherence_quality": round(quality, 4),
        "owner_recall": round(owner_recall, 4),
        "spam_burst_days": spam_burst_days,
        "unsol_vetoed": unsol_vetoed,
        "unsol_spoken": unsol_spoken,
        "interrupt_held": interrupt_held,
        "idle_surfaced": idle_surfaced,
        "challenge_grounded": challenge_grounded,
    }


def _niche_label(restraint: float, balance: float) -> tuple[str, str]:
    if restraint >= 0.65:
        return "quiet_restraint", "quiet restraint profile (high cooldown, prefers silent board traces)"
    if balance >= 0.65:
        return "balanced_carryover", "balanced daily rhythm profile (focus hold + curiosity carryover + poise)"
    return "expressive_bounded", "expressive bounded profile (faster cooldown within hard anti-spam cap)"


def replay_real_events_qd(
    business_rows: list[dict[str, Any]],
    *,
    base_bus: PartBus | None = None,
    existing_tree_names: set[str] | None = None,
    seed: int = 7,
    budget: int = 96,
    min_events: int = 6,
    max_candidates: int = 3,
    bins: int = 5,
) -> dict[str, Any]:
    """Replay real on-disk events with MAP-Elites and emit anchored shadow candidates."""
    events = _extract_replay_events(business_rows)
    if len(events) < max(1, int(min_events)):
        return {
            "candidates": [],
            "archive_size": 0,
            "replayed_events": len(events),
            "reason": "insufficient_events",
        }

    rng = random.Random(int(seed))
    archive: dict[tuple[int, int], tuple[_QDGenome, dict[str, Any]]] = {}

    def _cell(m: dict[str, Any]) -> tuple[int, int]:
        bx = min(bins - 1, max(0, int(float(m["restraint_index"]) * bins)))
        by = min(bins - 1, max(0, int(float(m["engagement_balance"]) * bins)))
        return (bx, by)

    total_evals = max(12, int(budget))
    bootstrap = max(8, total_evals // 3)
    for i in range(total_evals):
        if i < bootstrap or not archive:
            g = _QDGenome.random(rng)
        else:
            parent = rng.choice(list(archive.values()))[0]
            g = parent.mutate(rng)
        m = _evaluate_genome(g, events)
        if not m["viable"]:
            continue
        c = _cell(m)
        if c not in archive or m["coherence_quality"] > archive[c][1]["coherence_quality"]:
            archive[c] = (g, m)

    if not archive:
        return {
            "candidates": [],
            "archive_size": 0,
            "replayed_events": len(events),
            "reason": "no_viable_niches",
        }

    # Select up to `max_candidates` maximally diverse viable elites (quietest, best-balanced, most-expressive)
    ranked = sorted(archive.items(), key=lambda kv: kv[1][1]["coherence_quality"], reverse=True)
    picks: list[tuple[tuple[int, int], _QDGenome, dict[str, Any]]] = []
    seen_cells: set[tuple[int, int]] = set()

    def _add_pick(item: tuple[tuple[int, int], tuple[_QDGenome, dict[str, Any]]]) -> None:
        cell, (g, m) = item
        if cell not in seen_cells and len(picks) < max_candidates:
            seen_cells.add(cell)
            picks.append((cell, g, m))

    # 1. Highest coherence + balance elite
    _add_pick(max(ranked, key=lambda kv: (kv[1][1]["engagement_balance"] + kv[1][1]["coherence_quality"])))
    # 2. Quietest viable elite
    _add_pick(max(ranked, key=lambda kv: (kv[1][1]["restraint_index"], kv[1][1]["coherence_quality"])))
    # 3. Most expressive viable elite (lowest restraint that still passes zero-spam hard gate)
    _add_pick(min(ranked, key=lambda kv: (kv[1][1]["restraint_index"], -kv[1][1]["coherence_quality"])))
    # 4. Backfill remaining slots with top-ranked distinct archive cells so real archives never collapse to 1
    for item in ranked:
        if len(picks) >= max_candidates:
            break
        _add_pick(item)

    anchor_seqs = [ev.seq for ev in events[-20:]]
    existing = set(existing_tree_names or ())
    candidates: list[dict[str, Any]] = []
    used_names: set[str] = set()

    for idx, (cell, genome, metrics) in enumerate(picks):
        slug, desc = _niche_label(metrics["restraint_index"], metrics["engagement_balance"])
        node_name = f"qd_niche_{slug}"
        if node_name in used_names:
            node_name = f"qd_niche_{slug}_{cell[0]}_{cell[1]}"
        used_names.add(node_name)
        op = "edit" if node_name in existing else "add"

        parts_cfg = genome.to_bus().to_config()
        summary_text = (
            f"Daily rhythm profile ({slug}): cooldown={int(round(genome.cooldown_seconds))}s, "
            f"max_unsolicited={genome.max_daily_unsolicited}/day, "
            f"focus_hold={genome.hysteresis_margin:.2f}, "
            f"curiosity_carryover={'on' if genome.curiosity_enabled else 'off'}, "
            f"evidence_poise={'on' if genome.evidence_enabled else 'off'}."
        )
        candidates.append({
            "name": node_name,
            "op": op,
            "kind": "leaf",
            "parent": "context_assembly",
            "when": {
                "all": [
                    {"fact": "chat_others", "is": False},
                    {"fact": "chat_is_daily", "is": True},
                    {"action": "wake"},
                ]
            },
            "do": {"inject": {"text": summary_text}},
            "about": f"QD shadow candidate ({desc})",
            "stage": "shadow",
            "requires_owner_confirmation": True,
            "source_event_seqs": list(anchor_seqs),
            "qd_metadata": {
                "niche": slug,
                "cell": [cell[0], cell[1]],
                "restraint_index": metrics["restraint_index"],
                "engagement_balance": metrics["engagement_balance"],
                "coherence_quality": metrics["coherence_quality"],
                "replayed_events": len(events),
                "micro_parts_config": parts_cfg,
            },
        })

    return {
        "candidates": candidates,
        "archive_size": len(archive),
        "replayed_events": len(events),
        "reason": "ok",
    }
