"""Contract and disk recovery tests for the agent's topology-anchored memory."""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_ROOT = Path(__file__).resolve().parents[1]
for _rel in ("src", "packages/agent"):
    _path = str(_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from harness_agent.memory.atomic_memory import (
    AtomicMemory,
    AtomicMemoryStore,
    ContactRelation,
    OpenLoop,
    ProjectionError,
)
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.world_substrate import WorldEvent

_HOUR = 3600.0
_T = 100.0 * _HOUR


def _link(graph: EventTopologyGraph, seq: int, src: str, *targets: str) -> None:
    # Distinct actors isolate ref edges from incidental temporal co-occurrence.
    graph.ingest_event(WorldEvent(
        seq=seq, ts=_T, kind="object.invoked", actor_id=f"actor-{seq}", source_id=src,
        target_ids=targets, caused_by={"kind": "wake", "ref_id": f"wake-{seq}"},
    ))


def _redirect_directory(link: Path, outside: Path) -> None:
    if os.name == "nt":
        import _winapi

        # Directory junctions resolve outside the root without being symlinks.
        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)


class AtomicMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "memory_log.jsonl"
        self.state = self.root / "atomic_memory.json"
        self.store = AtomicMemoryStore(self.root, clock=lambda: _T)

    def audit(self):
        return [json.loads(line) for line in self.log.read_bytes().splitlines()]

    def test_contacts_and_domains_filter_every_return_path_before_limiting(self):
        # The same topology anchor intentionally joins all four scopes.
        scopes = {
            "home": ("owner", "owner", "owner"),
            "alice": ("peer", "person-a", "peer"),
            "brian": ("peer", "person-b", "peer"),
            "notice": ("public", "group-g", "group"),
        }
        for label, (domain, contact, role) in scopes.items():
            scope = {"trust_domain": domain, "contact_id": contact}
            relation = self.store.upsert_contact_relation(
                role=role, **scope, style_notes=[label], boundaries=[f"boundary-{label}"],
                shared_topics=[f"interest-{label}"],
            )
            self.assertIsInstance(relation, ContactRelation)
            self.assertEqual(self.store.get_contact_relation(contact), relation)
            anchor = dict(**scope, topology_node_ids=["topic"], source_event_ids=[f"source-{label}"])
            self.store.add_memory("preference", f"body-{label}", memory_id=f"m-{label}", **anchor)
            self.store.open_loop(f"pending-{label}", loop_id=f"l-{label}", **anchor)
            done = self.store.open_loop(f"closed-{label}", loop_id=f"c-{label}", **anchor)
            self.store.transition_loop(done.loop_id, "resolved", evidence_event_id=f"proof-{label}")

        graph = EventTopologyGraph()
        _link(graph, 1, "cue", "topic")
        store = AtomicMemoryStore(self.root)
        for domain, contact, visible in (
            ("owner", None, set(scopes)),
            ("peer", "person-a", {"alice", "notice"}),
            ("peer", "person-b", {"brian", "notice"}),
            ("public", None, {"notice"}),
        ):
            with self.subTest(domain=domain, contact=contact):
                viewer = {"trust_domain": domain, "contact_id": contact}
                result = store.recall_by_topology(["cue"], graph, _T, include_resolved_loops=True, **viewer)
                memories = {f"m-{label}" for label in visible}
                loops = {f"l-{label}" for label in visible}
                closed = {f"c-{label}" for label in visible}
                self.assertCountEqual(result["recalled_memory_ids"], memories)
                self.assertCountEqual([m["memory_id"] for m in result["memories"]], memories)
                self.assertCountEqual([item["loop_id"] for item in result["open_loops"]], loops)
                self.assertCountEqual([item["loop_id"] for item in result["resolved_loops"]], closed)
                self.assertCountEqual(result["recalled_loop_ids"], [
                    {"loop_id": key, "status": "open" if key in loops else "resolved"}
                    for key in loops | closed
                ])
                for forbidden in set(scopes) - visible:
                    self.assertNotIn(forbidden, json.dumps(result))
                active = store.open_loops_for_node("topic", _T, **viewer)
                self.assertCountEqual([item.loop_id for item in active], loops)
                self.assertEqual(store.node_tension("topic", _T, **viewer), len(loops))
                limited = store.recall_by_topology(["topic"], None, _T, limit=1, **viewer)
                self.assertEqual(len(limited["recalled_memory_ids"]) + len(limited["recalled_loop_ids"]), 1)

        alice = {"trust_domain": "peer", "viewer_contact_id": "person-a"}
        self.assertEqual(store.get_contact_relation("person-a", **alice).style_notes, ("alice",))
        self.assertIsNone(store.get_contact_relation("person-b", **alice))
        self.assertIsNone(store.get_contact_relation("owner", **alice))
        self.assertIsNone(store.get_contact_relation("person-a", trust_domain="public"))
        # A peer lookup without a viewer is refused rather than read as the target itself.
        with self.assertRaises(ValueError):
            store.get_contact_relation("person-a", trust_domain="peer")
        self.assertIsNone(store.get_contact_relation("person-a", trust_domain="peer", viewer_contact_id="person-b"))
        self.assertEqual(store.get_contact_relation("group-g", trust_domain="public").boundaries, ("boundary-notice",))

    def test_decay_uses_last_transition_and_sums_distinct_loops(self):
        fast = self.store.open_loop("first", topology_node_ids=["n"], half_life_s=10, base_tension=1.5)
        slow = self.store.open_loop("second", topology_node_ids=["n", "other"], base_tension=0.5)
        self.assertIsInstance(fast, OpenLoop)
        self.assertEqual(fast.tension(_T - 1), 1.5)
        self.assertEqual(fast.tension(_T + 10), 0.75)
        self.assertAlmostEqual(fast.tension(_T + 5), 1.5 / math.sqrt(2))
        self.assertEqual(slow.tension(_T + 72 * _HOUR), 0.25)
        self.assertEqual(self.store.node_tension("n", _T), 2.0)
        self.assertEqual(self.store.node_tension("absent", _T), 0.0)
        active = self.store.transition_loop(fast.loop_id, "active", now=_T + 10)
        self.assertEqual(active.created_at, _T)
        self.assertEqual(active.tension(_T + 20), 0.75)
        self.assertAlmostEqual(self.store.node_tension("n", _T + 20), 0.75 + slow.tension(_T + 20))
        self.assertEqual(self.store.open_loops_for_node("other", _T), [slow])

    def test_only_forward_transitions_and_resolution_requires_evidence(self):
        for via_active in (False, True):
            for target in ("resolved", "dropped"):
                with self.subTest(via_active=via_active, target=target):
                    item = self.store.open_loop("question", topology_node_ids=["anchor"])
                    key = item.loop_id
                    if via_active:
                        self.store.transition_loop(key, "active")
                    before = self.log.read_bytes()
                    for evidence in (None, "", "  "):
                        with self.assertRaises(ValueError):
                            self.store.transition_loop(key, "resolved", evidence_event_id=evidence)
                    with self.assertRaises(ValueError):
                        self.store.transition_loop(key, "open")
                    self.assertEqual(self.log.read_bytes(), before)
                    evidence = "produced" if target == "resolved" else None
                    final = self.store.transition_loop(key, target, now=_T + 1, evidence_event_id=evidence)
                    self.assertEqual(final.tension(_T + 1), 0.0)
                    self.assertEqual(final.evidence_event_id, evidence)
                    if target == "resolved":
                        self.assertEqual(final.resolved_at, _T + 1)
                    for status in ("open", "active", "resolved", "dropped"):
                        with self.assertRaises(ValueError):
                            self.store.transition_loop(key, status, now=_T + 2, evidence_event_id="again")
        self.assertEqual(self.store.node_tension("anchor", _T + 2), 0.0)
        result = self.store.recall_by_topology(["anchor"], None, _T + 2, include_resolved_loops=True)
        self.assertEqual([row["status"] for row in result["resolved_loops"]], ["resolved", "resolved"])
        self.assertEqual(result["open_loops"], [])

    def test_invalid_inputs_never_commit(self):
        self.store.add_memory("boundary", "keep private", memory_id="existing", topology_node_ids=["a"])
        before = self.log.read_bytes()
        for field, value in (
            ("base_tension", 0), ("base_tension", 1.51), ("base_tension", math.nan),
            ("half_life_s", True), ("half_life_s", math.inf), ("half_life_s", -1),
            ("now", math.nan), ("trust_domain", "other"), ("trust_domain", "peer"),
            ("source_event_ids", [" "]), ("topology_node_ids", "abc"),
        ):
            with self.subTest(field=field, value=value), self.assertRaises((ValueError, TypeError)):
                self.store.open_loop("no", **{field: value})
        for attempt in (
            lambda: self.store.add_memory("unknown", "text"),
            lambda: self.store.add_memory("fact", " "),
            lambda: self.store.add_memory("episode", "collision", memory_id="existing"),
            lambda: self.store.add_memory("fact", "peer", trust_domain="peer"),
            lambda: self.store.upsert_contact_relation("who", "invalid", trust_domain="owner"),
            lambda: self.store.recall_by_topology(["a"], None, _T, trust_domain="peer"),
            lambda: self.store.recall_by_topology(["a"], None, _T, trust_domain="typo"),
            lambda: self.store.recall_by_topology(["a"], None, _T, limit=-1),
            lambda: self.store.snapshot("../escape", _T),
            lambda: self.store.snapshot("a/b", _T),
        ):
            with self.assertRaises((TypeError, ValueError)):
                attempt()
        self.assertEqual(self.log.read_bytes(), before)

    def test_one_hop_uses_weight_recency_and_query_time_without_writes(self):
        graph = EventTopologyGraph(persist_dir=self.root, clock=lambda: _T)
        _link(graph, 1, "cue", "strong", "weak")
        _link(graph, 2, "cue", "strong")
        _link(graph, 3, "strong", "two-hops")
        self.assertGreater(graph.edge_weight("cue", "strong", _T), graph.edge_weight("cue", "weak", _T))
        for key, node, ts in (
            ("a", "weak", _T), ("b", "strong", _T - 24 * _HOUR), ("c", "strong", _T),
            ("d", "two-hops", _T), ("e", "unrelated", _T),
        ):
            self.store.add_memory("episode", key, memory_id=key, topology_node_ids=[node], now=ts)
        self.store.save()
        graph.save()
        graph_log = graph.edge_log()
        files = (self.log, self.state, self.root / "topology_state.json", self.root / "topology_log.jsonl")
        before = [p.read_bytes() for p in files]
        result = self.store.recall_by_topology(["cue", "cue"], graph, _T)
        self.assertCountEqual(result["recalled_memory_ids"], ["a", "b", "c"])
        self.assertEqual(result["recalled_memory_ids"][0], "c")
        self.assertEqual(self.store.recall_by_topology(["cue"], graph, _T, limit=1)["recalled_memory_ids"], ["c"])
        self.assertEqual(self.store.recall_by_topology(["cue"], None, _T)["memories"], [])
        # At this point expose_neighbors() itself would checkpoint the decay.
        later = _T + 300 * _HOUR
        self.assertLess(graph.edge_weight("cue", "strong", later), graph.vis_threshold)
        self.assertEqual(self.store.recall_by_topology(["cue"], graph, later)["memories"], [])
        self.assertEqual(graph.edge_log(), graph_log)
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_duck_typed_port_uses_requested_time_and_deduplicates(self):
        class Port:
            def expose_neighbors(self, node_id, now):
                calls.append((node_id, now))
                return [{"node_id": "target", "weight": 0.7}]

        calls = []
        loop = self.store.open_loop("idea", topology_node_ids=["target", "other"])
        result = self.store.recall_by_topology(["x", "y"], Port(), _T + 0.25)
        self.assertCountEqual(calls, [("x", _T + 0.25), ("y", _T + 0.25)])
        self.assertEqual(result["recalled_loop_ids"], [{"loop_id": loop.loop_id, "status": "open"}])

    def test_recall_port_visibility_precedes_raw_edge_weights(self):
        class FilteredPort:
            vis_threshold = 0.05

            def expose_neighbors(self, node_id, now):
                return [{"node_id": "published", "weight": 0.7}]

            def edge_weight(self, u, v, *, t):
                # The raw graph contains a stronger edge hidden by the port.
                return 1.0 if v == "filtered" else 0.7

        for node in ("published", "filtered"):
            self.store.add_memory("fact", node, memory_id=node, topology_node_ids=[node])
        self.store.open_loop("hidden", topology_node_ids=["filtered"])
        result = self.store.recall_by_topology(["cue"], FilteredPort(), _T)
        self.assertEqual(result["recalled_memory_ids"], ["published"])
        self.assertEqual(result["recalled_loop_ids"], [])
        self.assertNotIn("filtered", json.dumps(result))

    def test_context_free_restart_recalls_anchors_and_excludes_closed_items(self):
        graph = EventTopologyGraph(persist_dir=self.root)
        for i in range(5):
            anchor = [f"node-{i}"]
            _link(graph, i + 1, f"cue-{i}", *anchor)
            self.store.add_memory("fact", f"fact {i}", memory_id=f"m-{i}", topology_node_ids=anchor)
            self.store.open_loop("resume", loop_id=f"l-{i}", topology_node_ids=anchor)
            old = self.store.open_loop("completed", topology_node_ids=anchor)
            self.store.transition_loop(old.loop_id, "resolved", evidence_event_id=f"artifact-{i}")
        graph.save()
        self.store.save()
        # Reconstruct both stores solely from disk; no message or session input.
        reloaded = AtomicMemoryStore(self.root)
        graph = EventTopologyGraph(persist_dir=self.root)
        for i in range(5):
            result = reloaded.recall_by_topology([f"cue-{i}"], graph, _T + 24 * _HOUR)
            self.assertEqual(result["recalled_memory_ids"], [f"m-{i}"])
            self.assertEqual(result["recalled_loop_ids"], [{"loop_id": f"l-{i}", "status": "open"}])
            self.assertEqual(result["resolved_loops"], [])
            self.assertEqual([row["summary"] for row in result["open_loops"]], ["resume"])

    def test_stage_snapshot_is_immutable_and_audit_is_ordered_even_at_equal_times(self):
        memory = self.store.add_memory(
            "skill_hint", "line one\nline two", source_event_ids=["event-1"], topology_node_ids=["node"],
        )
        self.assertIsInstance(memory, AtomicMemory)
        loop = self.store.open_loop("follow up", topology_node_ids=["node"], source_event_ids=["event-2"])
        self.store.upsert_contact_relation("owner", "owner", trust_domain="owner", style_notes=["brief"])
        snapshot = self.store.snapshot("stage", _T)
        self.assertEqual(snapshot.parent, self.root / "memory_snapshots")
        self.assertEqual(snapshot.name, "stage_4.json")
        before = snapshot.read_bytes()
        stage = json.loads(before)
        self.assertEqual(stage["seq"], 4)
        self.assertEqual(stage["memories"][0]["content"], memory.content)
        self.assertEqual(stage["loops"][0]["status"], "open")
        self.assertEqual(stage["contacts"][0]["style_notes"], ["brief"])
        self.store.deactivate_memory(memory.memory_id, reason="corrected", evidence_event_id="correction")
        self.store.transition_loop(loop.loop_id, "resolved", evidence_event_id="artifact")
        self.store.save()
        self.store.load()
        self.assertEqual(snapshot.read_bytes(), before)
        result = self.store.recall_by_topology(["node"], None, _T)
        self.assertEqual(result["memories"], [])
        self.assertEqual(result["recalled_loop_ids"], [])
        rows = self.audit()
        self.assertEqual([r["op"] for r in rows], [
            "add_memory", "open_loop", "upsert_contact", "snapshot", "deactivate_memory", "transition_loop",
        ])
        self.assertEqual([r["seq"] for r in rows], list(range(1, 7)))
        required = {
            "ts", "op", "item_id", "item_kind", "source_event_id", "evidence_event_id",
            "trust_domain", "status", "topology_node_ids", "summary",
        }
        for row in rows:
            self.assertFalse(required - row.keys())
            self.assertEqual(row["ts"], _T)
        self.assertEqual(rows[0]["source_event_id"], "event-1")
        self.assertEqual(rows[1]["topology_node_ids"], ["node"])
        self.assertEqual(rows[3]["item_id"], "stage")
        self.assertEqual(rows[4]["status"], "inactive")
        self.assertEqual(rows[4]["evidence_event_id"], "correction")
        self.assertEqual(rows[5]["item_id"], loop.loop_id)
        self.assertEqual(rows[5]["status"], "resolved")
        self.assertEqual(rows[5]["evidence_event_id"], "artifact")

    def test_recover_stale_state_and_torn_tail_then_continue_sequence(self):
        memory = self.store.add_memory("fact", "obsolete", topology_node_ids=["n"])
        self.store.save()
        stale = self.state.read_bytes()
        self.store.deactivate_memory(memory.memory_id)
        loop = self.store.open_loop("remember", topology_node_ids=["n"])
        self.store.transition_loop(loop.loop_id, "active")
        committed = self.log.read_bytes()
        self.state.write_bytes(stale)
        self.log.write_bytes(committed + b'{"seq":5,"summary":"\xe6')
        restored = AtomicMemoryStore(self.root, clock=lambda: _T)
        result = restored.recall_by_topology(["n"], None, _T)
        self.assertEqual(result["memories"], [])
        self.assertEqual(result["recalled_loop_ids"], [{"loop_id": loop.loop_id, "status": "active"}])
        restored.transition_loop(loop.loop_id, "resolved", evidence_event_id="artifact")
        self.assertTrue(self.log.read_bytes().startswith(committed))
        self.assertEqual([r["seq"] for r in self.audit()], [1, 2, 3, 4, 5])
        self.assertEqual(AtomicMemoryStore(self.root).node_tension("n", _T), 0.0)

    def test_complete_corrupt_audit_record_is_not_a_torn_tail(self):
        self.store.open_loop("question", topology_node_ids=["n"])
        corrupt = self.log.read_bytes() + b"{bad-json}\n"
        self.log.write_bytes(corrupt)
        with self.assertRaises(ValueError):
            AtomicMemoryStore(self.root)
        self.assertEqual(self.log.read_bytes(), corrupt)

    def test_an_edited_but_parseable_journal_row_is_refused(self):
        self.store.add_memory("fact", "owner-secret", topology_node_ids=["n"], trust_domain="owner")
        rows = self.log.read_bytes().splitlines(keepends=True)
        row = json.loads(rows[-1])
        self.assertEqual(row["trust_domain"], "owner")
        for field, value in (("trust_domain", "public"), ("status", "inactive"), ("summary", "rewritten")):
            with self.subTest(field=field):
                edited = dict(row, **{field: value})  # still valid JSON, record left intact
                tampered = b"".join(rows[:-1]) + (json.dumps(edited) + "\n").encode()
                self.log.write_bytes(tampered)
                with self.assertRaises(ValueError):
                    AtomicMemoryStore(self.root)
                self.assertEqual(self.log.read_bytes(), tampered)
        self.log.write_bytes(b"".join(rows))
        self.assertEqual(len(AtomicMemoryStore(self.root).recall_by_topology(["n"], None, _T)["memories"]), 1)

    def test_a_snapshot_directory_redirected_outside_the_store_is_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        link = self.root / "memory_snapshots"
        _redirect_directory(link, Path(outside.name))
        self.store.open_loop("resume", topology_node_ids=["n"])
        before = self.log.read_bytes()
        with self.assertRaisesRegex(ValueError, "snapshot directory"):
            self.store.snapshot("stage", _T)
        self.assertEqual(list(Path(outside.name).iterdir()), [])
        self.assertEqual(self.log.read_bytes(), before)

    def test_a_journal_shortened_under_a_live_store_is_refused(self):
        self.store.add_memory("fact", "first", topology_node_ids=["n"])
        self.store.add_memory("fact", "second", topology_node_ids=["n"])
        first = self.log.read_bytes().splitlines(keepends=True)[0]
        self.log.write_bytes(first)  # the second committed operation disappears behind the store's back
        with self.assertRaisesRegex(ValueError, "shortened"):
            self.store.add_memory("fact", "third", topology_node_ids=["n"])
        self.assertEqual(self.log.read_bytes(), first)

    def test_replay_rejects_valid_json_disagreeing_with_record(self):
        item = self.store.open_loop("pending", topology_node_ids=["n"], trust_domain="owner")
        self.store.transition_loop(item.loop_id, "active")
        original = self.log.read_bytes()
        checkpoint = self.state.read_bytes()
        for field, value in (("trust_domain", "public"), ("status", "resolved")):
            with self.subTest(field=field):
                first, second = original.splitlines(keepends=True)
                row = json.loads(second)
                row[field] = value
                corrupt = first + json.dumps(row).encode() + b"\n"
                self.log.write_bytes(corrupt)
                with self.assertRaisesRegex(ValueError, "invalid memory journal at seq 2"):
                    AtomicMemoryStore(self.root)
                self.assertEqual(self.log.read_bytes(), corrupt)
                self.assertEqual(self.state.read_bytes(), checkpoint)
        self.log.write_bytes(original)
        restored = AtomicMemoryStore(self.root)
        self.assertEqual(restored.open_loops_for_node("n", _T)[0].status, "active")
        self.assertEqual(restored.open_loops_for_node("n", _T, trust_domain="public"), [])

    def test_snapshot_directory_cannot_redirect_writes_or_recovery_outside_store(self):
        root = self.root / "agent"
        outside = self.root / "outside"
        outside.mkdir()
        store = AtomicMemoryStore(root)
        store.add_memory("fact", "private", topology_node_ids=["n"], now=_T)
        stage = store.snapshot("before", _T)
        before = store.log_path.read_bytes()
        link = stage.parent
        link.rename(root / "original")
        _redirect_directory(link, outside)
        self.assertEqual(link.resolve(), outside.resolve())
        with self.assertRaisesRegex(ValueError, "invalid snapshot directory"):
            store.snapshot("after", _T)
        with self.assertRaisesRegex(ValueError, "invalid snapshot directory"):
            AtomicMemoryStore(root)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(store.log_path.read_bytes(), before)

    def test_live_writer_rejects_shortened_log_even_with_matching_old_checkpoint(self):
        memory = self.store.add_memory("fact", "obsolete", topology_node_ids=["n"])
        prefix = self.log.read_bytes()
        stale = self.state.read_bytes()
        self.store.deactivate_memory(memory.memory_id)
        committed = self.log.read_bytes()
        # Both projections agree on the old prefix. Only this live writer knows it lost a row.
        self.log.write_bytes(prefix)
        self.state.write_bytes(stale)
        with self.assertRaisesRegex(ValueError, "memory journal was shortened"):
            self.store.load()
        with self.assertRaisesRegex(ValueError, "memory journal was shortened"):
            self.store.add_memory("fact", "later", topology_node_ids=["n"])
        self.assertEqual(self.log.read_bytes(), prefix)
        self.assertEqual(self.state.read_bytes(), stale)
        self.assertEqual(self.store.recall_by_topology(["n"], None, _T)["memories"], [])
        self.log.write_bytes(committed)
        self.store.add_memory("fact", "later", topology_node_ids=["n"])
        self.assertEqual([row["seq"] for row in self.audit()], [1, 2, 3])

    def test_reject_unsafe_snapshot_names_before_commit(self):
        self.store.open_loop("resume", topology_node_ids=["n"])
        before = self.log.read_bytes()
        for name in ("图" * 100, "CON.stage", "lpt1.txt", "aux.1", "NUL.test"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.store.snapshot(name, _T)
        self.assertEqual(self.log.read_bytes(), before)
        self.assertEqual(AtomicMemoryStore(self.root).node_tension("n", _T), 1.0)

    def test_missing_checkpoint_and_interrupted_snapshot_rebuild_each_at_its_own_seq(self):
        memory = self.store.add_memory("relation_note", "earlier", topology_node_ids=["a"])
        with (
            patch("harness_agent.memory.atomic_memory.atomic_write", side_effect=OSError("disk full")),
            self.assertRaises(ProjectionError) as exc,
        ):
            self.store.snapshot("phase", _T)
        self.assertTrue(exc.exception.committed)
        self.assertEqual((exc.exception.seq, exc.exception.item_id), (2, "phase"))
        # Persist a later change, then simulate loss of both projections.
        self.store.deactivate_memory(memory.memory_id, reason="obsolete")
        stage = self.root / "memory_snapshots" / "phase_2.json"
        self.assertTrue(stage.exists())
        stage.unlink()
        self.state.unlink()
        restored = AtomicMemoryStore(self.root)
        self.assertTrue(json.loads(stage.read_bytes())["memories"][0]["active"])
        self.assertFalse(json.loads(self.state.read_bytes())["memories"][0]["active"])
        self.assertEqual(restored.recall_by_topology(["a"], None, _T)["memories"], [])
        self.assertEqual([row["seq"] for row in self.audit()], [1, 2, 3])

    def test_append_error_does_not_commit_and_checkpoint_error_does(self):
        self.store.add_memory("fact", "first", memory_id="m1", topology_node_ids=["n"])
        before = self.log.read_bytes()
        with (
            patch("harness_agent.memory.atomic_memory.os.fsync", side_effect=OSError("sync failed")),
            self.assertRaises(OSError),
        ):
            self.store.add_memory("fact", "lost", memory_id="m2", topology_node_ids=["n"])
        self.assertEqual(self.log.read_bytes(), before)
        with (
            patch("harness_agent.memory.atomic_memory.atomic_write", side_effect=OSError("disk full")),
            self.assertRaises(ProjectionError) as exc,
        ):
            self.store.add_memory("fact", "durable", topology_node_ids=["n"])
        self.assertTrue(exc.exception.committed)
        self.assertEqual(exc.exception.seq, 2)
        rows = AtomicMemoryStore(self.root).recall_by_topology(["n"], None, _T)
        self.assertCountEqual(rows["recalled_memory_ids"], ["m1", exc.exception.item_id])
        self.assertEqual([row["seq"] for row in self.audit()], [1, 2])

    def test_two_writers_share_one_order_and_cannot_reopen_terminal_loop(self):
        other = AtomicMemoryStore(self.root, clock=lambda: _T)
        loop = self.store.open_loop("idea", topology_node_ids=["n"])
        other.transition_loop(loop.loop_id, "resolved", evidence_event_id="done")
        with self.assertRaises(ValueError):
            self.store.transition_loop(loop.loop_id, "active")
        self.assertEqual(self.store.node_tension("n", _T), 0.0)
        self.store.add_memory("boundary", "public", topology_node_ids=["n"])
        other.snapshot("joined", _T)
        self.assertEqual([row["seq"] for row in self.audit()], [1, 2, 3, 4])
        self.assertEqual(len(other.recall_by_topology(["n"], None, _T)["memories"]), 1)

    def test_incomplete_journal_cannot_revive_a_deactivated_memory(self):
        item = self.store.add_memory("preference", "earlier", topology_node_ids=["n"])
        stale = self.log.read_bytes()
        self.store.deactivate_memory(item.memory_id)
        self.log.write_bytes(stale)
        with self.assertRaises(ValueError):
            AtomicMemoryStore(self.root)
        self.assertFalse(json.loads(self.state.read_bytes())["memories"][0]["active"])

    def test_stable_ranking_and_detached_projections_after_recovery(self):
        for key in ("z", "a"):
            self.store.add_memory("fact", key, memory_id=key, topology_node_ids=["n"])
        result = self.store.recall_by_topology(["n"], None, _T)
        self.assertEqual(result["recalled_memory_ids"], ["a", "z"])
        result["memories"][0]["topology_node_ids"].clear()
        result["memories"][0]["content"] = "tampered"
        clean = self.store.recall_by_topology(["n"], None, _T)
        self.assertEqual(clean["memories"][0]["content"], "a")
        self.state.write_text('{"seq":null}', encoding="utf-8")
        self.assertEqual(AtomicMemoryStore(self.root).recall_by_topology(["n"], None, _T), clean)


if __name__ == "__main__":
    unittest.main()
