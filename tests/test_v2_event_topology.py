"""Unit, decay dynamics, stochastic matrix, and AST DAG tests for Wave 1A ``EventTopologyGraph``."""

from __future__ import annotations

import ast
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _p = str((_ROOT / _rel).resolve())
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.places.event_topology import (
    EdgeMutationRecord,
    EventTopologyGraph,
    NeighborExposure,
    TopologyPort,
)
from harness_agent.places.world_substrate import (
    SharedSubstrate,
    WorldEvent,
)


class TestEventTopologyGraph(unittest.TestCase):
    def test_three_object_chain_passive_exposure_and_96h_co_occurrence_fadeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            t0 = 10_000.0
            now_box = [t0]
            sub = SharedSubstrate(
                base / "personal",
                persist_dir=base / "persist",
                clock=lambda: now_box[0],
            )
            graph = EventTopologyGraph(
                persist_dir=base / "persist",
                substrate=sub,
                auto_subscribe=True,
                clock=lambda: now_box[0],
            )

            # Event 1 (t0): node_a explicitly references node_b (`ref` edge) and declares a structural
            # link between node_b and permanent_anchor (`struct` floor).
            sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=t0,
                    kind="object.invoked",
                    actor_id="agent_alpha",
                    source_id="node_a",
                    target_ids=("node_b",),
                    struct_links=(("node_b", "permanent_anchor"),),
                    action="produce",
                    outcome_key="ok:a",
                    caused_by={"kind": "wake", "ref_id": "wk-100"},
                )
            )
            # Event 2 (t0 + 180s): same actor touches node_b -> builds bidirectional `co` with node_a
            # and reinforces existing connection.
            now_box[0] = t0 + 180.0
            sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=now_box[0],
                    kind="object.invoked",
                    actor_id="agent_alpha",
                    source_id="node_b",
                    action="inspect",
                    outcome_key="ok:b",
                    caused_by={"kind": "event", "event_id": "ev-00000001"},
                )
            )
            # Event 3 (t0 + 360s): same actor touches node_c -> builds pure `co` edge node_b <-> node_c.
            now_box[0] = t0 + 360.0
            sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=now_box[0],
                    kind="object.invoked",
                    actor_id="agent_alpha",
                    source_id="node_c",
                    action="share",
                    outcome_key="ok:c",
                    caused_by={"kind": "event", "event_id": "ev-00000002"},
                )
            )

            # 10 minutes after start (t0 + 600s): visiting node_b zero-LLM exposes node_a, node_c,
            # and permanent_anchor.
            t_10m = t0 + 600.0
            exposed_10m = graph.expose_neighbors("node_b", k=5, t=t_10m)
            exposed_ids_10m = [n.node_id for n in exposed_10m]
            self.assertIn("node_a", exposed_ids_10m)
            self.assertIn("node_c", exposed_ids_10m)
            self.assertIn("permanent_anchor", exposed_ids_10m)
            by_id_10m = {n.node_id: n for n in exposed_10m}
            self.assertIsInstance(by_id_10m["node_c"], NeighborExposure)
            self.assertGreater(by_id_10m["node_c"].channels["co"], graph.vis_threshold)
            self.assertEqual(by_id_10m["node_c"].channels["ref"], 0.0)
            self.assertGreater(by_id_10m["node_a"].channels["ref"], 0.0)
            self.assertGreater(by_id_10m["node_a"].channels["co"], 0.0)
            self.assertEqual(by_id_10m["node_c"].state_summary["last_outcome_key"], "ok:c")

            # Reinforce node_b <-> node_c once more at t0 + 600s to exercise `reinforce` mutation op.
            now_box[0] = t_10m
            sub.emit_event(
                WorldEvent(
                    seq=0,
                    ts=t_10m,
                    kind="object.invoked",
                    actor_id="agent_alpha",
                    source_id="node_c",
                    action="ping",
                    outcome_key="ok:c2",
                )
            )

            # After idling 96 hours: co-occurrence edges decay by exp(-96/24) = exp(-4) ~= 0.0183 < 0.05!
            t_96h = t_10m + 96.0 * 3600.0
            self.assertLess(graph.channel_weights("node_b", "node_c", t=t_96h)["co"], graph.vis_threshold)
            exposed_96h = graph.expose_neighbors("node_b", k=5, t=t_96h)
            exposed_ids_96h = [n.node_id for n in exposed_96h]
            # Pure co-occurrence neighbor `node_c` MUST have faded out below vis_threshold!
            self.assertNotIn("node_c", exposed_ids_96h)
            # Permanent `struct` floor and slower 72h `ref` link remain visible at 96h.
            self.assertIn("permanent_anchor", exposed_ids_96h)
            self.assertIn("node_a", exposed_ids_96h)

            # Verify EdgeMutationRecord log contains create, reinforce, and decay entries,
            # and repeated query at 97h does NOT spam duplicate threshold-crossing decay records.
            logs_after_96h = graph.edge_log()
            ops_seen = {rec.op for rec in logs_after_96h}
            self.assertEqual(ops_seen, {"create", "reinforce", "decay"})
            decay_bc_96 = [
                r
                for r in logs_after_96h
                if r.op == "decay" and r.src == "node_b" and r.dst == "node_c" and r.channel == "co"
            ]
            self.assertEqual(len(decay_bc_96), 1)
            self.assertGreaterEqual(decay_bc_96[0].prev_weight, graph.vis_threshold)
            self.assertLess(decay_bc_96[0].new_weight, graph.vis_threshold)

            graph.expose_neighbors("node_b", k=5, t=t_96h + 3600.0)
            decay_bc_97 = [
                r
                for r in graph.edge_log()
                if r.op == "decay" and r.src == "node_b" and r.dst == "node_c" and r.channel == "co"
            ]
            self.assertEqual(len(decay_bc_97), 1)

            # After 240h, `ref` edge (tau=72h) also fades below 0.05 while `struct` floor stays intact.
            t_240h = t_10m + 240.0 * 3600.0
            exposed_240h = [n.node_id for n in graph.expose_neighbors("node_b", k=5, t=t_240h)]
            self.assertEqual(exposed_240h, ["permanent_anchor"])
            graph.close()

    def test_topology_port_row_stochastic_self_loops_and_mass_conserving_diffusion(self) -> None:
        graph = EventTopologyGraph()
        self.assertIsInstance(graph, TopologyPort)

        graph.ensure_node("isolated_island")
        graph.ingest_event(
            WorldEvent(
                seq=1,
                ts=100.0,
                kind="object.invoked",
                actor_id="agent_1",
                source_id="hub",
                target_ids=("leaf_1", "leaf_2"),
            )
        )
        # Create a directed-only dead-end sink by setting alpha_ref_back=0 on a second graph.
        dir_graph = EventTopologyGraph(alpha_ref_back=0.0)
        dir_graph.ensure_node("isolated_0")
        dir_graph.ingest_event(
            WorldEvent(
                seq=1,
                ts=50.0,
                kind="object.exogenous",
                actor_id="",
                source_id="source_only",
                target_ids=("sink_only",),
            )
        )

        for g in (graph, dir_graph):
            nodes = g.nodes()
            mat = g.transition_matrix(t=120.0)
            self.assertEqual(tuple(sorted(mat.keys())), nodes)
            for u in nodes:
                row = mat[u]
                self.assertEqual(tuple(sorted(row.keys())), nodes)
                for val in row.values():
                    self.assertGreaterEqual(val, 0.0)
                self.assertAlmostEqual(sum(row.values()), 1.0, places=14)

        mat_dir = dir_graph.transition_matrix(t=120.0)
        self.assertEqual(mat_dir["isolated_0"]["isolated_0"], 1.0)
        self.assertEqual(mat_dir["sink_only"]["sink_only"], 1.0)
        self.assertEqual(mat_dir["source_only"]["sink_only"], 1.0)

        # Seam verification for W1B shielding diffusion: S^(k+1) = (1 - gamma) M + gamma W_tilde^T S^(k)
        # Total mass 1^T S^(k) must equal 1^T M to within < 1e-12 at every step!
        gamma = 0.35
        nodes = graph.nodes()
        mat = graph.transition_matrix(t=120.0)
        m_vec = {nid: float(idx + 1) * 0.75 for idx, nid in enumerate(nodes)}
        total_m = sum(m_vec.values())
        s_vec = dict(m_vec)
        for _ in range(25):
            next_s: dict[str, float] = {}
            for v in nodes:
                inflow = sum(mat[u][v] * s_vec[u] for u in nodes)
                next_s[v] = (1.0 - gamma) * m_vec[v] + gamma * inflow
            s_vec = next_s
            self.assertLess(abs(sum(s_vec.values()) - total_m), 1e-12)

    def test_visibility_filtering_and_zero_cross_agent_leakage(self) -> None:
        graph = EventTopologyGraph()
        graph.ensure_node("secret_alice", vis=("alice",), state_summary={"tag": "private_a"})
        graph.ensure_node("public_doc", vis=("*",), state_summary={"tag": "public"})
        graph.ingest_event(
            WorldEvent(
                seq=1,
                ts=500.0,
                kind="object.invoked",
                actor_id="alice",
                source_id="hub",
                target_ids=("secret_alice", "public_doc"),
            )
        )

        alice_view = [n.node_id for n in graph.expose_neighbors("hub", t=510.0, vis_filter="alice")]
        bob_view = [n.node_id for n in graph.expose_neighbors("hub", t=510.0, vis_filter="bob")]
        pred_view = [
            n.node_id
            for n in graph.expose_neighbors(
                "hub", t=510.0, vis_filter=lambda nid: nid != "secret_alice"
            )
        ]
        self.assertEqual(set(alice_view), {"secret_alice", "public_doc"})
        self.assertEqual(bob_view, ["public_doc"])
        self.assertEqual(pred_view, ["public_doc"])

    def test_a_record_fewer_can_see_does_not_hide_the_node_from_those_who_could_see_it(self) -> None:
        graph = EventTopologyGraph()

        def record(seq: int, source: str, target: str, vis: tuple[str, ...]) -> None:
            graph.ingest_event(WorldEvent(seq=seq, ts=500.0, kind="object.invoked", actor_id="alice", source_id=source,
                                          target_ids=(target,), vis=vis))

        def seen_by(who: str) -> set[str]:
            return {n.node_id for n in graph.expose_neighbors("hub", t=510.0, vis_filter=who)}

        record(1, "post", "hub", ("*",))
        record(2, "post", "hub", ("alice", "carol"))
        record(3, "letter", "hub", ("alice",))
        self.assertEqual((seen_by("alice"), seen_by("bob")), ({"post", "letter"}, {"post"}))
        record(4, "letter", "hub", ("carol",))
        self.assertEqual((seen_by("alice"), seen_by("carol")), ({"post", "letter"}, {"post", "letter"}))

    def test_atomic_save_and_load_round_trip_instance_and_classmethod(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            state_file = pdir / "topology_state.json"
            log_file = pdir / "topology_log.jsonl"

            g1 = EventTopologyGraph(state_path=state_file, log_path=log_file)
            g1.ingest_event(
                WorldEvent(
                    seq=1,
                    ts=1000.0,
                    kind="object.invoked",
                    actor_id="agent_1",
                    source_id="n1",
                    target_ids=("n2",),
                    struct_links=(("n2", "n3"),),
                )
            )
            g1.ingest_event(
                WorldEvent(
                    seq=2,
                    ts=1120.0,
                    kind="object.invoked",
                    actor_id="agent_1",
                    source_id="n3",
                )
            )
            g1.save()
            self.assertTrue(state_file.is_file())
            self.assertTrue(log_file.is_file())

            # Verify JSONL log lines on disk match EdgeMutationRecord schema.
            disk_records = [
                EdgeMutationRecord.from_dict(json.loads(line))
                for line in log_file.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(disk_records, g1.edge_log())

            # 1) Classmethod load(state_file)
            g_cls = EventTopologyGraph.load(state_file)
            # 2) Instance load()
            g_inst = EventTopologyGraph()
            g_inst.load(state_file, log_path=log_file)

            t_eval = 1500.0
            for g_restored in (g_cls, g_inst):
                self.assertEqual(g_restored.nodes(), g1.nodes())
                self.assertEqual(g_restored.edge_log(), g1.edge_log())
                self.assertEqual(g_restored.transition_matrix(t=t_eval), g1.transition_matrix(t=t_eval))
                for u in g1.nodes():
                    for v in g1.nodes():
                        self.assertTrue(
                            math.isclose(
                                g_restored.edge_weight(u, v, t=t_eval),
                                g1.edge_weight(u, v, t=t_eval),
                                rel_tol=0.0,
                                abs_tol=1e-15,
                            )
                        )

    def test_ast_dag_and_anti_cheat_invariants_for_w1a_modules(self) -> None:
        places_dir = _ROOT / "packages" / "agent" / "harness_agent" / "places"
        sub_py = places_dir / "world_substrate.py"
        etg_py = places_dir / "event_topology.py"

        allowed_imports = {
            "world_substrate.py": {
                "harness.sdk",
                "harness_agent.places.world_kernel",
                "harness_agent.places.open_objects",
            },
            "event_topology.py": {
                "harness.sdk",
                "harness_agent.places.world_substrate",
            },
        }
        forbidden_substrings = (
            "objective_broadcast",
            "dynamics",
            "memory",
            "tree",
            "session",
            "runtime",
            "life_",
            "identity",
            "safety",
            "browser",
            "workspace",
            "chats",
            "moments",
            "feeds",
            "commons",
            "seed_objects",
        )
        forbidden_subjective_idents = {
            "preference",
            "preferences",
            "reward",
            "rewards",
            "personality",
            "mood",
            "homeostat",
            "sleep",
            "Timer",
        }

        for path in (sub_py, etg_py):
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=path.name)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertEqual(
                        node.level,
                        0,
                        f"{path.name}:{node.lineno}: relative imports are forbidden in harness_agent",
                    )
                    mod = node.module or ""
                    for bad in forbidden_substrings:
                        self.assertNotIn(bad, mod, f"{path.name}:{node.lineno}: forbidden import {mod!r}")
                    if mod.startswith(("harness", "harness_agent")):
                        self.assertIn(
                            mod,
                            allowed_imports[path.name],
                            f"{path.name}:{node.lineno}: unexpected internal import {mod!r}",
                        )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        for bad in forbidden_substrings:
                            self.assertNotIn(
                                bad,
                                alias.name,
                                f"{path.name}:{node.lineno}: forbidden import {alias.name!r}",
                            )
                        if alias.name.startswith(("harness", "harness_agent")):
                            self.assertIn(
                                alias.name,
                                allowed_imports[path.name],
                                f"{path.name}:{node.lineno}: unexpected internal import {alias.name!r}",
                            )
                elif isinstance(node, ast.Name):
                    self.assertNotIn(
                        node.id,
                        forbidden_subjective_idents,
                        f"{path.name}:{node.lineno}: forbidden subjective/timer identifier {node.id!r}",
                    )
                elif isinstance(node, ast.Attribute):
                    self.assertNotIn(
                        node.attr,
                        forbidden_subjective_idents,
                        f"{path.name}:{node.lineno}: forbidden subjective/timer attribute {node.attr!r}",
                    )


if __name__ == "__main__":
    unittest.main()
