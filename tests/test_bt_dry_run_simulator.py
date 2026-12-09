import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from harness_agent import host
from harness_agent.memory.state import Identity, save
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life


class TestBTDryRunSimulator(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {
            "HARNESS_DATA": str(root / "data"), "HARNESS_HOME": str(root / "home"),
        }))
        identity = Identity("neon")
        self.model = mock.Mock(side_effect=AssertionError("simulation invoked a model"))
        self.now = 1_796_400_000.0
        self.life = Life(identity, model=self.model, clock=lambda: self.now, orient_on_start=False)
        self.addCleanup(self.life.close)
        self.tree = self.life.tree
        self.server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda _identity: self.life)})

    def simulate(self, **probe):
        return host.tree(self.server, {"identity": self.life.identity.id, "action": "simulate", **probe})

    def test_owner_message_wakes_llm(self):
        result = self.simulate(event={"kind": "owner.message", "place": MAIN, "addressed": True, "text": "hi"})

        self.assertTrue(result["wakes_llm"])
        self.assertFalse(result["zero_llm"])
        self.assertEqual(result["primary"]["name"], "owner_message")
        self.assertIn(["root", "dispatch", "owner_message"], result["lit_paths"])
        self.assertGreaterEqual(result["duration_ms"], 0)
        self.model.assert_not_called()

    def test_folder_reflex_does_not_change_live_tree_or_stats(self):
        name = "mute_folder"
        event = {"kind": "folder.changed", "place": "repo", "addressed": False}
        self.tree.add(name, {"event": "folder.changed", "place": "repo"}, {"nothing": True},
                      parent="dispatch", before="named")
        self.tree.judge_tick({"event": event, "facts": {}, "now": self.now})
        stats_before = self.tree.stats_path.read_bytes()
        uses_before = self.tree.node(name)["uses"]
        head_before = self.tree.git.head_sha()
        lit_before = self.tree.lit.copy()
        self.tree.mark_running("named")

        result = self.simulate(event=event)

        self.assertTrue(result["zero_llm"])
        self.assertFalse(result["wakes_llm"])
        self.assertEqual(result["primary"]["name"], name)
        self.assertEqual(result["primary"]["do"], {"nothing": True})
        path = ["root", "dispatch", name]
        self.assertEqual(result["primary"]["path"], path)
        self.assertEqual(result["lit_paths"], [path, *(node["path"] for node in result["contexts"])])
        self.assertIn("named", result["halted"])
        self.assertIn("named", self.tree._running)
        self.assertEqual(self.tree.node(name)["uses"], uses_before)
        self.assertEqual(self.tree.lit, lit_before)
        self.assertEqual(self.tree.stats_path.read_bytes(), stats_before)
        self.assertEqual(self.tree.git.head_sha(), head_before)
        status = subprocess.check_output(["git", "status", "--porcelain"], cwd=self.tree.repo_dir, text=True)
        self.assertEqual(status, "")
        self.model.assert_not_called()

    def test_action_context_reports_its_inject_leaf_and_deduplicates_paths(self):
        name = "message_hint"
        injection = {"inject": {"text": "Keep messages concise"}}
        self.tree.add(name, {"action": "send_message"}, injection,
                      parent="context_assembly", about="Message style")
        path = ["root", "context_assembly", name]

        result = self.simulate(probe_action={"name": "send_message", "verb": "send_message"})

        self.assertIn({"name": name, "about": "Message style", "kind": "leaf", "do": injection, "path": path},
                      result["contexts"])
        self.assertEqual(result["lit_paths"].count(path), 1)

    def test_fact_overrides_do_not_mutate_the_blackboard_or_life(self):
        name = "low_battery"
        self.tree.add(name, {"fact": "battery", "below": 20}, {"nothing": True},
                      parent="dispatch", before="named")
        self.life.record_owner_active()
        self.now += 30
        self.life.facts["battery"] = 95
        facts_before = dict(self.life.facts)
        save(self.life.chats.folder(MAIN) / "state.json", {"messages": [{"role": "user", "content": "hi"}]})
        self.life._context_overflow_halted[MAIN] = {"msg_count": 2}
        limits_path = self.life.identity.directory / "usage" / "limits.json"
        limits_path.unlink(missing_ok=True)

        self.assertNotIn(name, [node["name"] for node in self.simulate()["taken"]])
        result = self.simulate(chat=MAIN, facts={"battery": 15})

        self.assertEqual(result["primary"]["name"], name)
        self.assertEqual(self.life.facts, facts_before)
        self.assertEqual(self.life._context_overflow_halted[MAIN], {"msg_count": 2})
        self.assertFalse(limits_path.exists())

    def test_chat_probe_rejects_non_identifier(self):
        with self.assertRaisesRegex(ValueError, "identity/session IDs"):
            self.simulate(chat="../other")
