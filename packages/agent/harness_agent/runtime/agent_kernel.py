"""Ghost Bot v2 Wave 3 agent kernel: one agent's evaluate, reflex, model and act loop over the seven modules.

This is the composition root of contract §6 (A3, A4). Every trace lands in the modules' logs (the
substrate's ``events.jsonl``, SDH's ``wakes.jsonl``, BTSG's ``tree_growth_log.jsonl``, the ledger's call and
start records, AMS's journal). The one file it writes itself is ``kernel_incidents.jsonl`` next to SDH's state:
an evaluation SDH could not persist (its state write failed) is not acted on, and the stranded ``wake_id`` is
named there, so a ``wake_model`` row without a call can be told apart from a call that was lost. It imports none of the seven modules and no concrete
world object. The caller builds them and passes them in, so the gate's DAG is untouched and a scenario
runner can swap any object for a stand-in. The driver owns the clock and decides when to call in.

Wiring order:

1. **Field.** OBF diffuses over ETG at ``now``; each registered object's broadcast is a candidate, and the
   row records the field's ``snapshot_hash()`` as ``field_hash``. ``now`` always comes from the driver
   (a scenario clock in tests, whatever the runner passes in Wave 4); the kernel never reads the wall clock.
2. **Filtered sources cost no wake.** Before SDH evaluates, BTSG names the sources its noise filters absorb
   right now (``filtered_nodes``); they go to SDH as ``low_signal_nodes``. SDH never lets one of them take
   the wake from a real source at or above the threshold, and leaves them out of the next scheduled
   crossing. When a filtered source wins anyway (nothing real is at the threshold), the row is
   ``zero_llm_reflex``, no wake or satiation is charged, and BTSG records the hit under that ``wake_id``.
3. **Skills and boundaries.** A ``wake_model`` row goes to BTSG first. A reused skill's steps run as
   WorldObject calls with ``caused_by = {kind: wake, ref_id: wake_id}`` (A3); a boundary block ends there.
   Neither calls the model.
4. **The model only through the ledger.** GCC compiles the context and ``LLMCallLedger.invoke_logged``
   writes the start record before inference, with the row's ``wake_id`` and a wake cause.
5. **Act.** The model's plan is at most one WorldObject call, caused by the same wake. Its receipt
   settles the slow weight (``record_outcome``) and, if it targeted an open loop, resolves that loop with
   the invocation's event as evidence.
6. **Threshold crossings are scheduled from the row.** The row of every evaluation gives
   ``due() == (next_wakeup_time, wake_id)``. ``on_due`` evaluates with
   ``{kind: threshold_crossing, from_wake_id, scheduled_at}`` copied from that row, never recomputed.

Owner messages are answered through the same ledger with ``caused_by = {kind: owner, ref_id: message_id}``
and no ``wake_id``: the reply is caused by the owner, not by a wake evaluation.

``disabled`` switches a module off for ablations and negative controls (keys ``SUB``, ``ETG``, ``OBF``,
``AMS``, ``SDH``, ``BTSG``, ``GCC``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

MODULES = ("SUB", "ETG", "OBF", "AMS", "SDH", "BTSG", "GCC")


@dataclass
class Turn:
    """What one evaluation did, for the driver. The logs remain the record."""

    rows: list[Any] = field(default_factory=list)
    woke: bool = False
    reflex: Any | None = None
    model_called: bool = False
    plan: dict[str, Any] | None = None
    receipts: list[Any] = field(default_factory=list)
    error: BaseException | None = None


class AgentKernel:
    def __init__(
        self, *, agent_id: str, substrate: Any, topology: Any, field: Any, ams: Any, sdh: Any, btsg: Any,
        gcc: Any, ledger: Any, model: Callable[..., str], model_name: str = "model", persona_core: str = "",
        clock: Callable[[], float], disabled: Iterable[str] = (),
        filter_policy: Callable[[str, Sequence[str], float], float | None] | None = None,
    ) -> None:
        self.disabled = frozenset(disabled)
        unknown = self.disabled - set(MODULES)
        if unknown:
            raise ValueError(f"unknown modules: {sorted(unknown)}")
        self.agent_id, self.substrate, self.topology, self.obf = agent_id, substrate, topology, field
        self.ams, self.sdh, self.btsg, self.gcc, self.ledger = ams, sdh, btsg, gcc, ledger
        self.model, self.model_name, self.persona_core, self.clock = model, model_name, persona_core, clock
        self.filter_policy = filter_policy
        self.wasted: dict[str, list[str]] = {}
        self._due: tuple[float, str] | None = None
        self._last_event: Any = None
        self._objects: list[Any] = []
        if not self.off("ETG"):
            substrate.subscribe(topology.ingest_event)
        if not self.off("OBF"):
            substrate.subscribe(field.ingest_event)
        if not self.off("BTSG"):
            substrate.subscribe(btsg.observe_event)
        substrate.subscribe(self._remember_event)

    def off(self, module: str) -> bool:
        return module in self.disabled

    def _remember_event(self, event: Any) -> None:
        self._last_event = event

    def register(self, obj: Any, *, caused_by: Mapping[str, Any]) -> None:
        self.substrate.register_object(obj, caused_by=dict(caused_by))
        self.obf.register_prior(obj.spec())
        self._objects.append(obj)

    # -- entry points for the driver ------------------------------------------------------------

    def on_event(self, event_id: str, now: float) -> Turn:
        return self.evaluate(now, {"kind": "event", "event_id": event_id})

    def on_schedule(self, schedule_id: str, creator: str, now: float) -> Turn:
        return self.evaluate(now, {"kind": "schedule", "schedule_id": schedule_id, "schedule_creator": creator})

    def due(self) -> tuple[float, str] | None:
        """``(scheduled_at, from_wake_id)`` of the next threshold crossing, from the latest row."""
        return self._due

    def on_due(self, now: float) -> Turn:
        if self._due is None:
            raise ValueError("no threshold crossing is scheduled")
        scheduled_at, from_wake_id = self._due
        if now < scheduled_at:
            raise ValueError("the scheduled crossing has not come yet")
        return self.evaluate(now, {"kind": "threshold_crossing", "from_wake_id": from_wake_id,
                                   "scheduled_at": scheduled_at})

    def owner_message(self, text: str, *, message_id: str, now: float,
                      history: Sequence[Mapping[str, Any]] = ()) -> str:
        """Answer the owner through the ledger. Caused by the owner, not by a wake."""
        turns = [*history, {"role": "user", "content": text}]
        cause = {"kind": "owner", "ref_id": message_id}
        if self.off("GCC"):
            return self.model(system_prompt="", messages=turns, tools_schema=[])
        ctx = self.gcc.compile_context(goal_kind="casual_chat", actor_id=self.agent_id, trust_domain="owner",
                                       now=now, recent_turns=turns, persona_core=self.persona_core)
        return self.ledger.invoke_logged(self.model, ctx, call_id=f"call-owner-{message_id}", wake_id=None,
                                         model=self.model_name, ts=now, caused_by=cause)

    # -- one evaluation -------------------------------------------------------------------------

    def broadcast(self, now: float) -> dict[str, dict[str, float]]:
        if self.off("SUB"):
            return {}
        topology = self.topology if not self.off("ETG") else type(self.topology)()
        self.obf.diffuse(topology, t=now)
        return {node: self.obf.broadcast_of(node) for node in self.obf.object_ids()}

    def evaluate(self, now: float, trigger: Mapping[str, Any]) -> Turn:
        turn = Turn()
        loops = None if self.off("AMS") else self.ams
        candidates = self.broadcast(now)
        # The version of the shared field this agent read, so two agents' rows can be paired (fable #884).
        field_hash = None if self.off("SUB") else self.obf.snapshot_hash()
        low = set() if self.off("BTSG") else set(self.btsg.filtered_nodes(self.sdh, now))
        try:
            decision = self.sdh.evaluate_candidates(candidates, now, eval_trigger=dict(trigger),
                                                    open_loops=loops, low_signal_nodes=low, field_hash=field_hash)
        except OSError as exc:
            # SDH could not persist this evaluation. If the row reached wakes.jsonl it stands (SDH replays it
            # on reopen), but the model is not called and nothing is retried in this instant: the incident
            # file names the stranded wake so "wake_model without a call" can be told apart from a lost call.
            self._record_incident(now, trigger, exc)
            turn.error = exc
            return turn
        turn.rows.append(decision)
        if decision.decision == "zero_llm_reflex":
            # Only when no real source is at the threshold: absorb the filtered one at no wake.
            turn.reflex = self.btsg.try_zero_llm_reflex(decision.winner_node, {"action_kind": "wake_model"},
                                                        loops, self.sdh, now, wake_id=decision.wake_id)
        last = decision
        self._due = None if last.next_wakeup_time is None else (last.next_wakeup_time, last.wake_id)
        # With SDH off any winner wakes the model, except one a filter already absorbed in this row.
        woke = last.woke if not self.off("SDH") else last.winner_node is not None and turn.reflex is None
        turn.woke = bool(woke)
        if woke:
            self._wake(last.winner_node, last.wake_id, now, loops, turn)
        return turn

    def _record_incident(self, now: float, trigger: Mapping[str, Any], exc: BaseException) -> None:
        """Append one line to ``<sdh state dir>/kernel_incidents.jsonl`` for an evaluation SDH could not settle."""
        rows = self.sdh.read_wakes()
        row = rows[-1] if rows and rows[-1].get("seq") == self.sdh._seq and rows[-1].get("ts") == now else None
        incident = {
            "ts": now, "kind": "evaluation_unsettled", "error_type": type(exc).__name__, "trigger": dict(trigger),
            "wake_id": None if row is None else row["wake_id"],
            "decision": None if row is None else row["decision"],
            "handled": "model_not_called",
        }
        path = self.sdh.state_dir / "kernel_incidents.jsonl"
        with path.open("ab") as fh:
            fh.write((json.dumps(incident, sort_keys=True) + "\n").encode("utf-8"))

    def _wake(self, node: str, wake_id: str, now: float, loops: Any, turn: Turn) -> None:
        cause = {"kind": "wake", "ref_id": wake_id}
        if not self.off("BTSG"):
            reflex = self.btsg.try_zero_llm_reflex(node, {"action_kind": "wake_model", "node_id": node}, loops,
                                                   self.sdh, now, wake_id=wake_id)
            if reflex.handled:
                turn.reflex = reflex
                if reflex.action == "skill_reuse":
                    self._reuse(reflex, node, wake_id, now, turn)
                return
        turn.model_called = True
        if self.off("GCC"):
            raw = self.model(system_prompt="", messages=[{"role": "user", "content": node}], tools_schema=[])
        else:
            ctx = self.gcc.compile_context(goal_kind="autonomous_wake", actor_id=self.agent_id,
                                           trust_domain="owner", now=now, cue_node_ids=(node,), winner_node=node,
                                           wake_id=wake_id, persona_core=self.persona_core)
            raw = self.ledger.invoke_logged(self.model, ctx, call_id=f"call-{wake_id}", wake_id=wake_id,
                                            model=self.model_name, ts=now, caused_by=cause)
        try:
            plan = json.loads(raw)
        except ValueError:
            plan = {"action": "none"}
        turn.plan = plan if isinstance(plan, dict) else {"action": "none"}
        useful = self._act(turn.plan, cause, now, turn)
        self._settle(node, wake_id, now, useful)

    def _reuse(self, reflex: Any, node: str, wake_id: str, now: float, turn: Turn) -> None:
        """Run a reused skill's steps as WorldObject calls caused by the wake (A3)."""
        cause = {"kind": "wake", "ref_id": wake_id}
        useful = True
        for step in reflex.payload.get("steps", ()):
            if not isinstance(step, Mapping) or "object" not in step or "action" not in step:
                useful = False  # a step this kernel cannot run as an object call; stop, do not guess
                break
            if not self._act(dict(step), cause, now, turn):
                useful = False
                break
        self._settle(node, wake_id, now, useful)

    def _act(self, plan: Mapping[str, Any], cause: Mapping[str, Any], now: float, turn: Turn) -> bool:
        if plan.get("action") in (None, "none") or "object" not in plan or self.off("SUB"):
            return False
        targets = tuple(plan.get("target_ids") or ())
        self._last_event = None
        receipt = self.substrate.invoke_object(self.agent_id, plan["object"], plan["action"],
                                               dict(plan.get("args") or {}), caused_by=dict(cause),
                                               target_ids=targets)
        turn.receipts.append(receipt)
        event = self._last_event
        if event is not None and (event.actor_id != self.agent_id or event.source_id != plan["object"]):
            event = None
        if receipt.ok and event is not None and targets and not self.off("AMS"):
            # Close only live loops anchored on the object acted on, with this invocation as evidence.
            live = {loop.loop_id for loop in self.ams.open_loops_for_node(plan["object"], now)}
            for target in targets:
                if target in live:
                    self.ams.transition_loop(target, "resolved", now=now, evidence_event_id=event.event_id)
        return bool(receipt.ok)

    def _settle(self, node: str, wake_id: str, now: float, useful: bool) -> None:
        self.sdh.record_outcome(node, now, valuable=useful, wake_id=wake_id)
        if useful or self.off("BTSG") or self.filter_policy is None:
            return
        wasted = self.wasted.setdefault(node, [])
        wasted.append(wake_id)
        threshold = self.filter_policy(node, tuple(wasted), self.sdh.slow_weight(node, now))
        if threshold is not None and not any(r["source_id"] == node for r in
                                             self.btsg.active_skills_and_rules()["noise_filters"]):
            self.btsg.crystallize_noise_filter(node, threshold, "silent", wasted, now=now)
