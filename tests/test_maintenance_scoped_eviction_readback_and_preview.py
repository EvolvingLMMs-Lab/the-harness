"""Regression tests for MaintenanceEngine scoped eviction, exact-scope readback, and preview replay counts."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as harness_settings
from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life


class _StubChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return ChatReply(text="<done>ok</done>", usage=dict(USAGE))


class TestMaintenanceScopedEvictionReadbackAndPreview(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        if hasattr(harness_settings, "reload"):
            harness_settings.reload()

    def tearDown(self):
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _make_life(self, now_ref):
        ident = Identity("default")
        lf = Life(ident, model=lambda *a, **k: _StubChat(), clock=lambda: now_ref[0], orient_on_start=False)
        lf.start()
        return lf

    def test_evict_oldest_maintenance_entry_respects_place_and_reports_accurately(self):
        now = [1000.0]
        lf = self._make_life(now)
        try:
            lf.identity.remember(
                "old_in_repo_a",
                "repo a entry",
                source="builtin.update_memory",
                scope="project",
                place="repo_a",
                now=1000.0,
            )
            lf.identity.remember(
                "old_in_repo_b",
                "repo b entry",
                source="builtin.update_memory",
                scope="project",
                place="repo_b",
                now=2000.0,
            )

            # Evicting in repo_b must evict old_in_repo_b, NOT pick repo_a's older key.
            ok, delete_op = lf.maintenance._evict_oldest_maintenance_entry(
                exclude_key="new_key",
                scope="project",
                place="repo_b",
                target_chat=None,
            )
            self.assertTrue(ok)
            self.assertIsNotNone(delete_op)
            self.assertEqual(delete_op["meta"]["key"], "old_in_repo_b")
            self.assertIsNotNone(lf.identity.memory_entry("old_in_repo_a", scope="project", place="repo_a"))
            self.assertIsNone(lf.identity.memory_entry("old_in_repo_b", scope="project", place="repo_b"))

            # When repo_b has no remaining evictable entry, must return (False, None).
            ok2, delete_op2 = lf.maintenance._evict_oldest_maintenance_entry(
                exclude_key="new_key",
                scope="project",
                place="repo_b",
                target_chat=None,
            )
            self.assertFalse(ok2)
            self.assertIsNone(delete_op2)
        finally:
            lf.close()

    def test_run_update_memory_readback_verifies_exact_scope_not_flattened_view(self):
        now = [time.time()]
        lf = self._make_life(now)
        try:
            ev = lf.experience.append(
                chat=MAIN,
                place="main",
                trust="private_owner",
                speaker="owner",
                speaker_role="owner",
                text="user said remember to use make test",
            )
            seq = int(ev["seq"])
            # Higher-precedence project entry shares the same key as the proposed private entry.
            lf.identity.remember(
                "deploy_cmd",
                "pytest -q",
                source="builtin.update_memory",
                scope="project",
                place="repo_a",
                now=now[0] - 10,
            )

            res = lf.maintenance.run_update_memory(
                MAIN,
                proposals=[
                    {
                        "key": "deploy_cmd",
                        "text": "make test",
                        "scope": "private",
                        "source_event_seqs": [seq],
                    }
                ],
            )
            self.assertEqual(res.get("rejected"), [])
            self.assertEqual(len(res.get("written") or []), 1)
            landed = lf.identity.memory_entry("deploy_cmd", scope="private")
            self.assertIsNotNone(landed)
            self.assertEqual(landed["text"], "make test")
        finally:
            lf.close()

    def test_run_evolve_tree_records_replayed_events_count(self):
        now = [time.time()]
        lf = self._make_life(now)
        try:
            ev = lf.experience.append(
                chat=MAIN,
                place="main",
                trust="private_owner",
                speaker="owner",
                speaker_role="owner",
                text="wake on custom ping",
            )
            seq = int(ev["seq"])
            for idx in range(3):
                lf.compiler.trace.append(
                    {
                        "time": now[0] - (30 - idx * 5),
                        "chat": MAIN,
                        "event_kind": "calendar.due",
                        "decision": "acted",
                        "facts": {"proactive": "on"},
                    }
                )

            res = lf.maintenance.run_evolve_tree(
                MAIN,
                candidates=[
                    {
                        "name": "ping_rule",
                        "op": "add",
                        "kind": "leaf",
                        "when": {"event": "ping.custom"},
                        "do": {"wake": True},
                        "about": "respond to custom ping",
                        "source_event_seqs": [seq],
                    }
                ],
            )
            staged = res.get("staged") or []
            self.assertEqual(len(staged), 1)
            self.assertGreaterEqual(staged[0]["preview"]["replayed"], 3)
        finally:
            lf.close()


if __name__ == "__main__":
    unittest.main()
