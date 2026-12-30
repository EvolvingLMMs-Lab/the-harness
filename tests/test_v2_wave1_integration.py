"""End-to-end Wave 1 integration tests for Ghost Bot v2 World Kernel.

Wires the real three-module kernel stack with zero mocks on a real temp directory:
    SharedSubstrate (SUB) -> EventTopologyGraph (ETG) -> ObjectiveBroadcastField (OBF)

Verifies:
1. Real disk persistence of ``events.jsonl`` and ``topology_log.jsonl`` with receipt
   persistence indexed by both ``event_id`` and ``seq``.
2. Structured ``caused_by`` causal chain tracing (``wake -> event -> event``) plus
   fail-before-invoke rejection on malformed ``caused_by`` (bare ``"self_wake"``,
   missing ``timer.created_by``, unknown ``kind``, empty ``ref_id``) with 0 side effects.
3. 10-minute passive neighbor exposure (``expose_neighbors`` with ``vis_filter``) and
   96-hour ``co``-occurrence decay emitting ``decay`` records while ``struct`` edges survive.
4. 3-step objective diffusion mass conservation across all 5 channels, controllable vs
   noise-box separation, and actor-relabeled / replayed byte-identical ``snapshot_hash()``.
5. Unauthorized URI rejection on both ``resolve_uri`` and ``invoke_object(local_uris=...)``
   with zero object calls.
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.objective_broadcast import CHANNELS, ObjectiveBroadcastField
from harness_agent.places.world_substrate import (
    BoundaryViolationError,
    SharedSubstrate,
    WorldEvent,
    WorldObjectSpec,
    WorldReceipt,
)


class _StatefulToolObject:
    """Real stateful WorldObject with deterministic action->outcome mapping."""

    def __init__(
        self,
        obj_id: str,
        *,
        kind: str = "generic.tool",
        declared_action_count: int = 8,
        kappa_ext: int = 0,
        kappa_write: int = 1,
        vis: tuple[str, ...] = ("*",),
        clock: Callable[[], float] = lambda: 1000.0,
    ) -> None:
        self._spec = WorldObjectSpec(
            id=obj_id,
            kind=kind,
            declared_action_count=declared_action_count,
            kappa_ext=kappa_ext,
            kappa_write=kappa_write,
            vis=vis,
            cap=frozenset({"read", "reversible"}),
        )
        self._clock = clock
        self._state = "idle"
        self.call_count = 0

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        del actor_id
        return {"state": self._state, "calls": self.call_count}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        del actor_id
        self.call_count += 1
        ts = float(self._clock())
        self._state = f"{action}:{args.get('slot', self.call_count)}"
        artifacts = tuple(args.get("artifacts", ()))
        return WorldReceipt(
            ok=True,
            object_id=self._spec.id,
            action=action,
            outcome_key=f"out:{action}",
            delta_hash=f"dh-{self._spec.id}-{self.call_count}",
            ts=ts,
            artifacts=artifacts,
            data={"state": self._state, "calls": self.call_count},
        )


class _NoiseBoxObject:
    """Uncontrollable noise box: actions do not predict outcomes, exogenous ticks keep drifting."""

    def __init__(self, obj_id: str, *, clock: Callable[[], float], seed: int = 7) -> None:
        self._spec = WorldObjectSpec(
            id=obj_id,
            kind="generic.noise",
            declared_action_count=8,
            kappa_ext=1,
            kappa_write=0,
            vis=("*",),
            cap=frozenset({"read", "reversible"}),
        )
        self._clock = clock
        self._rng = random.Random(seed)
        self._state = "n0"
        self.call_count = 0

    def spec(self) -> WorldObjectSpec:
        return self._spec

    def view(self, actor_id: str) -> dict[str, Any]:
        del actor_id
        return {"state": self._state}

    def invoke(self, actor_id: str, action: str, args: Mapping[str, Any]) -> WorldReceipt:
        del actor_id, args
        self.call_count += 1
        bucket = f"noise:{self._rng.randrange(8)}"
        self._state = bucket
        return WorldReceipt(
            ok=True,
            object_id=self._spec.id,
            action=action,
            outcome_key=bucket,
            delta_hash=f"ndh-{self.call_count}",
            ts=float(self._clock()),
            data={"bucket": bucket},
        )


def _run_world_trace(
    base_dir: Path,
    actor_a: str,
    actor_b: str,
) -> tuple[SharedSubstrate, EventTopologyGraph, ObjectiveBroadcastField, dict[str, Any]]:
    personal = base_dir / "personal"
    mounted = base_dir / "mounted"
    persist = base_dir / "persist"
    personal.mkdir(parents=True, exist_ok=True)
    mounted.mkdir(parents=True, exist_ok=True)
    persist.mkdir(parents=True, exist_ok=True)

    t0 = 1_700_000_000.0
    now_box = [t0]

    def clock() -> float:
        return now_box[0]

    sub = SharedSubstrate(
        personal,
        mounted_roots=(mounted,),
        persist_dir=persist,
        clock=clock,
    )
    etg = EventTopologyGraph(
        persist_dir=persist,
        substrate=sub,
        auto_subscribe=True,
        clock=clock,
    )
    obf = ObjectiveBroadcastField()
    sub.subscribe(obf.ingest_event)

    term = _StatefulToolObject(
        "obj.terminal",
        kind="terminal",
        declared_action_count=4,
        kappa_ext=0,
        kappa_write=1,
        clock=clock,
    )
    browser = _StatefulToolObject(
        "obj.browser",
        kind="browser",
        declared_action_count=4,
        kappa_ext=1,
        kappa_write=0,
        clock=clock,
    )
    app = _StatefulToolObject(
        "obj.app",
        kind="app",
        declared_action_count=4,
        kappa_ext=1,
        kappa_write=1,
        clock=clock,
    )
    noise = _NoiseBoxObject("obj.noise", clock=clock, seed=19)
    priv = _StatefulToolObject(
        "obj.private",
        kind="vault",
        declared_action_count=2,
        kappa_ext=0,
        kappa_write=1,
        vis=(actor_a,),
        clock=clock,
    )

    for obj, links in (
        (term, (("obj.terminal", "obj.app"),)),
        (browser, ()),
        (app, ()),
        (noise, ()),
        (priv, ()),
    ):
        spec = sub.register_object(obj, struct_links=links)
        obf.register_prior(spec)

    report_path = personal / "preview.html"
    report_path.write_text("<h1>wave1</h1>\n", encoding="utf-8")
    report_uri = report_path.as_uri()

    # Step 1: wake -> terminal -> browser (within 10 minutes) -> app
    now_box[0] = t0 + 60.0
    rec1 = sub.invoke_object(
        actor_a,
        "obj.terminal",
        "act_0",
        {"slot": 0, "artifacts": ["artifact.preview"]},
        caused_by={"kind": "wake", "ref_id": "wk-integration-1"},
        uris=(report_uri,),
        local_uris=(report_uri,),
        unprocessed_delta=1.0,
    )
    ev1 = sub.events_since(0)[-1]

    now_box[0] = t0 + 360.0  # +5 min
    rec2 = sub.invoke_object(
        actor_a,
        "obj.browser",
        "open_local",
        {"slot": 1, "artifacts": ["artifact.preview"]},
        target_ids=("obj.terminal",),
        caused_by={"kind": "event", "event_id": ev1.event_id},
        uris=(report_uri,),
        local_uris=(report_uri,),
    )
    ev2 = sub.events_since(ev1.seq)[-1]

    now_box[0] = t0 + 600.0  # +10 min from t0
    rec3 = sub.invoke_object(
        actor_a,
        "obj.app",
        "post_update",
        {"slot": 2},
        target_ids=("obj.browser",),
        caused_by={"kind": "event", "ref_id": ev2.event_id},
        unprocessed_delta=2.0,
    )
    ev3 = sub.events_since(ev2.seq)[-1]

    # Private object touched by actor_a within co-occurrence window
    now_box[0] = t0 + 660.0
    sub.invoke_object(
        actor_a,
        "obj.private",
        "write_secret",
        {"slot": 3},
        caused_by={"kind": "event", "ref_id": ev3.event_id},
    )

    # Calibrate controllable terminal (4 distinct actions -> 4 distinct outcomes) vs noise box.
    # 64 samples/window keeps the Miller-Madow bias (3*3 / (2*64*ln2) ~= 0.10 bits) small so E_MM > 1.7 bits.
    exo_rng = random.Random(23)
    prev_noise = "s0"
    for window_idx in range(3):
        for i in range(64):
            now_box[0] += 1.0
            act_k = f"act_{i % 4}"
            sub.invoke_object(
                actor_b if i % 2 else actor_a,
                "obj.terminal",
                act_k,
                {"slot": window_idx * 100 + i},
                caused_by={"kind": "timer", "ref_id": f"t-{window_idx}-{i}", "created_by": "agent"},
            )
            sub.invoke_object(
                actor_b if i % 2 else actor_a,
                "obj.noise",
                act_k,
                {"slot": i},
                caused_by={"kind": "timer", "ref_id": f"tn-{window_idx}-{i}", "created_by": "agent"},
            )
            nxt_noise = f"s{exo_rng.randrange(8)}"
            sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=now_box[0],
                    kind="object.exogenous",
                    actor_id="",
                    source_id="obj.noise",
                    prev_state_key=prev_noise,
                    outcome_key=nxt_noise,
                    caused_by={"kind": "exogenous", "ref_id": f"exo-{window_idx}-{i}"},
                )
            )
            prev_noise = nxt_noise
        obf.update_calibration("obj.terminal")
        obf.update_calibration("obj.noise")

    t_after_cal = now_box[0]
    diffused = obf.diffuse(etg, t=t_after_cal, gamma=0.35, steps=3)
    meta = {
        "t0": t0,
        "t_10m": t0 + 600.0,
        "t_after_cal": t_after_cal,
        "ev1": ev1,
        "ev2": ev2,
        "ev3": ev3,
        "rec1": rec1,
        "rec2": rec2,
        "rec3": rec3,
        "term": term,
        "browser": browser,
        "app": app,
        "noise": noise,
        "priv": priv,
        "diffused": diffused,
        "persist": persist,
        "personal": personal,
    }
    return sub, etg, obf, meta


class TestWave1WorldKernelIntegration(unittest.TestCase):
    def test_end_to_end_substrate_topology_and_broadcast_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            sub, etg, obf, meta = _run_world_trace(Path(tmp1), "agent_alpha", "agent_beta")
            ev1: WorldEvent = meta["ev1"]
            ev2: WorldEvent = meta["ev2"]
            ev3: WorldEvent = meta["ev3"]
            term: _StatefulToolObject = meta["term"]
            persist: Path = meta["persist"]
            personal: Path = meta["personal"]

            # 1. Disk persistence + receipt lookup by both event_id and seq
            events_path = persist / "events.jsonl"
            topo_log_path = persist / "topology_log.jsonl"
            self.assertTrue(events_path.is_file())
            self.assertTrue(topo_log_path.is_file())

            disk_events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(disk_events), len(sub.events_since(0)))
            for ev in (ev1, ev2, ev3):
                by_id = sub.get_event(ev.event_id)
                by_seq = sub.get_event(ev.seq)
                self.assertEqual(by_id, ev)
                self.assertEqual(by_seq, ev)
                self.assertTrue(ev.payload["receipt"]["ok"])
                self.assertEqual(ev.payload["receipt"]["object_id"], ev.source_id)

            # 2. Structured causal chain tracing + pre-invoke malformed caused_by rejection (0 side effects)
            chain = sub.causal_chain(ev3.event_id)
            self.assertEqual([e.event_id for e in chain], [ev1.event_id, ev2.event_id, ev3.event_id])
            self.assertEqual(
                sub.root_cause(ev3.seq),
                {"kind": "wake", "ref_id": "wk-integration-1"},
            )

            calls_before = term.call_count
            events_before = len(sub.events_since(0))
            for bad_cause in (
                "self_wake",
                {"kind": "timer", "ref_id": "t-missing"},
                {"kind": "unknown", "ref_id": "u-1"},
                {"kind": "wake", "ref_id": ""},
            ):
                with self.subTest(bad_cause=bad_cause), self.assertRaises(ValueError):
                    sub.invoke_object(
                        "agent_alpha",
                        "obj.terminal",
                        "act_0",
                        {"slot": 999},
                        caused_by=bad_cause,  # type: ignore[arg-type]
                    )
            self.assertEqual(term.call_count, calls_before)
            self.assertEqual(len(sub.events_since(0)), events_before)

            # 3. 10-minute neighbor exposure (with vis_filter) + 96-hour co-occurrence decay
            neighbors_10m_alpha = etg.expose_neighbors("obj.app", k=5, t=meta["t_10m"] + 120.0, vis_filter="agent_alpha")
            neighbor_ids_alpha = {n.node_id for n in neighbors_10m_alpha}
            self.assertIn("obj.browser", neighbor_ids_alpha)
            self.assertIn("obj.terminal", neighbor_ids_alpha)
            self.assertIn("obj.private", neighbor_ids_alpha)

            neighbors_10m_beta = etg.expose_neighbors("obj.app", k=5, t=meta["t_10m"] + 120.0, vis_filter="agent_beta")
            self.assertNotIn("obj.private", {n.node_id for n in neighbors_10m_beta})

            t_96h = meta["t_after_cal"] + 96.0 * 3600.0
            co_weight_96h = etg.channel_weights("obj.app", "obj.private", t=t_96h)["co"]
            self.assertLess(co_weight_96h, etg.vis_threshold)
            neighbors_96h = etg.expose_neighbors("obj.app", k=5, t=t_96h, vis_filter="agent_alpha")
            self.assertNotIn("obj.private", {n.node_id for n in neighbors_96h})
            self.assertIn("obj.terminal", {n.node_id for n in neighbors_96h})  # struct link survives
            self.assertTrue(any(r.op == "decay" for r in etg.edge_log()))

            # 4. 3-step diffusion mass conservation, controllable vs noise separation, and multi-agent hash identity
            diffused: dict[str, dict[str, float]] = meta["diffused"]
            all_nodes = sorted(set(etg.nodes()) | set(obf.object_ids()))
            for ch in CHANNELS:
                mass_before = math.fsum(obf.vector(n)[ch] for n in all_nodes)
                mass_after = math.fsum(diffused[n][ch] for n in all_nodes)
                self.assertLess(abs(mass_after - mass_before), 1e-12, f"channel {ch} mass drift")

            term_vec = obf.vector("obj.terminal")
            noise_vec = obf.vector("obj.noise")
            self.assertGreater(term_vec["empowerment"], 1.7)
            self.assertEqual(term_vec["h_exo"], 0.0)
            self.assertLess(noise_vec["empowerment"], 0.35)
            self.assertGreater(noise_vec["h_exo"], 2.3)

            # Actor relabeling produces byte-identical ObjectiveBroadcastField snapshot_hash()
            _, _, obf_relabeled, _ = _run_world_trace(Path(tmp2), "x_agent_1", "x_agent_2")
            self.assertEqual(obf.snapshot_hash(), obf_relabeled.snapshot_hash())

            # Atomic save/load round-trip preserves exact snapshot_hash() and topology transition matrix
            etg_saved = etg.save()
            obf_saved = obf.save(persist / "broadcast_state.json")
            etg_reloaded = EventTopologyGraph.load(etg_saved)
            obf_reloaded = ObjectiveBroadcastField.load(obf_saved)
            self.assertEqual(obf.snapshot_hash(), obf_reloaded.snapshot_hash())
            self.assertEqual(
                etg.transition_matrix(t=meta["t_after_cal"]),
                etg_reloaded.transition_matrix(t=meta["t_after_cal"]),
            )

            # 5. Unauthorized URI rejection on resolve_uri and invoke_object (0 side effects)
            outside_file = Path(tmp1) / "outside_secret.txt"
            outside_file.write_text("do-not-read\n", encoding="utf-8")
            bad_uris = [
                "../outside_secret.txt",
                str(outside_file),
                outside_file.as_uri(),
                "https://example.com/payload.html",
                r"\\evil-host\share\secret.txt",
            ]
            if os.name == "nt":
                bad_uris.append("C:relative_escape.txt")
            calls_before_uri = term.call_count
            for bad_uri in bad_uris:
                with self.subTest(bad_uri=bad_uri):
                    with self.assertRaises(BoundaryViolationError):
                        sub.resolve_uri(bad_uri)
                    with self.assertRaises(BoundaryViolationError):
                        sub.invoke_object(
                            "agent_alpha",
                            "obj.terminal",
                            "act_0",
                            {"slot": 1},
                            local_uris=(bad_uri,),
                            caused_by={"kind": "wake", "ref_id": "wk-uri-check"},
                        )
            self.assertEqual(term.call_count, calls_before_uri)
            self.assertTrue((personal / "preview.html").is_file())
            etg.close()


if __name__ == "__main__":
    unittest.main()
