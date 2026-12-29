"""Contract tests for project place reordering SSOT (`places.reorder`, `Life.reorder_places`, host API)."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock


class TestProjectReorder(unittest.TestCase):
    def test_reorder_persists_project_order_and_preserves_non_projects_and_unlisted(self):
        from harness_agent.places import places as places_module

        with tempfile.TemporaryDirectory() as tmp:
            identity_dir = Path(tmp) / "id"
            identity_dir.mkdir(parents=True)
            identity = SimpleNamespace(directory=identity_dir, id="default")
            initial = [
                {"id": "proj-a", "kind": "folder", "title": "A", "folder": "/a"},
                {"id": "qq", "kind": "qq", "title": "QQ"},
                {"id": "proj-b", "kind": "ssh", "title": "B", "target": "host", "folder": "/b"},
                {"id": "proj-c", "kind": "folder", "title": "C", "folder": "/c"},
                {"id": "browser", "kind": "browser", "title": "Browser"},
            ]
            places_module.store(identity, initial)

            # Reorder subset with duplicates and unknown ID: preserves non-project slots & unlisted projects
            out = places_module.reorder(identity, ["proj-c", "unknown-id", "proj-c", "proj-a"])
            self.assertEqual([r["id"] for r in out], ["proj-c", "qq", "proj-a", "proj-b", "browser"])
            reloaded = places_module.load(identity)
            self.assertEqual([r["id"] for r in reloaded], ["proj-c", "qq", "proj-a", "proj-b", "browser"])

            with self.assertRaises(ValueError):
                places_module.reorder(identity, "not-a-list")

    def test_host_places_reorder_updates_live_life_order(self):
        from harness_agent import host as agent_host
        from harness_agent.places import places as places_module
        from harness_agent.runtime.life import Life

        with tempfile.TemporaryDirectory() as tmp:
            identity_dir = Path(tmp) / "id"
            identity_dir.mkdir(parents=True)
            identity = SimpleNamespace(directory=identity_dir, id="default")
            rows = [
                {"id": "p1", "kind": "folder", "title": "P1", "folder": "/1"},
                {"id": "p2", "kind": "folder", "title": "P2", "folder": "/2"},
                {"id": "p3", "kind": "ssh", "title": "P3", "target": "h", "folder": "/3"},
            ]
            places_module.store(identity, rows)

            life = object.__new__(Life)
            life.identity = identity
            life.places = {
                r["id"]: SimpleNamespace(describe=lambda r=r: dict(r))
                for r in rows
            }

            with mock.patch.object(agent_host, "_life", return_value=life):
                res = agent_host.places(SimpleNamespace(), {"action": "reorder", "order": ["p3", "p1", "p2"]})
            self.assertEqual([p["id"] for p in res["places"]], ["p3", "p1", "p2"])
            self.assertEqual(list(life.places.keys()), ["p3", "p1", "p2"])
            self.assertEqual([r["id"] for r in places_module.load(identity)], ["p3", "p1", "p2"])


if __name__ == "__main__":
    unittest.main()
