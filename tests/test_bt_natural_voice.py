"""Contract tests for the Ghost Bot `natural_voice` soft Behavior Tree inject node:
1. Present on `agent/ghost-bot` (factory-optimized branch), strictly absent from `t_min`.
2. Delivered via Behavior Tree context assembly (NOT hardcoded in static system prompt),
   unified across legacy, native-tools, and ACP (`native_agent=True`) backends without duplication.
3. Fully evolvable via `tree_evolve` (disable/edit immediately changes turn-time voice context).
4. L4 scope write-locality refusals avoid leaking internal `scope identity/place:` jargon.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import settings as harness_settings
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity


class _DummyChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return {"text": "ok"}


class TestBtNaturalVoice(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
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

    def test_natural_voice_on_ghost_bot_not_t_min_and_evolvable(self):
        ident = Identity("default")
        life = Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life.start()
        try:
            # 1. Default Ghost Bot branch includes soft `natural_voice` inject leaf.
            node = life.tree.node("natural_voice")
            self.assertIsNotNone(node)
            self.assertEqual(node["invariant"], "soft")
            self.assertEqual(node["kind"], "leaf")
            self.assertIn("inject", node["do"])

            # 2. Pure `t_min` branch does NOT contain `natural_voice`.
            life.tree.git_checkout("t_min")
            self.assertIsNone(life.tree.node("natural_voice"))
            life.tree.git_checkout("agent/ghost-bot")
            self.assertIsNotNone(life.tree.node("natural_voice"))

            # 3. Expression habit lives in Behavior Tree turn context (NOT hardcoded static system prompt),
            #    unified across all 3 backends and never duplicated.
            sess = life._session("main")
            marker = "I speak as one continuous person in natural language"
            for run_stub in (
                type("LegacyRun", (), {"native_agent": False, "uses_native_tools": False})(),
                type("NativeToolsRun", (), {"native_agent": False, "uses_native_tools": True})(),
                type("AcpRun", (), {"native_agent": True, "uses_native_tools": False})(),
            ):
                sess._task_run = run_stub
                static_sys = sess._static_system()
                self.assertNotIn(marker, static_sys)
                self.assertNotIn("internal debugging monologues", static_sys)
                for job_kind, act_name in (("owner", "respond"), ("wake", "wake")):
                    sess._job_kind = job_kind
                    sess._current_action = {"name": act_name, "chat": "main", "place": None, "others": False}
                    try:
                        dyn = sess._dynamic_system()
                        self.assertEqual(dyn.count(marker), 1, f"expected single BT injection for {type(run_stub).__name__}/{act_name}")
                    finally:
                        sess._current_action = None

            # 4. Disabling or editing `natural_voice` via tree_evolve immediately updates turn context.
            life.levels["main"] = "owner"
            life.tree_evolve("main", {"op": "disable", "name": "natural_voice"})
            sess._job_kind = "owner"
            sess._current_action = {"name": "respond", "chat": "main", "place": None, "others": False}
            try:
                self.assertNotIn(marker, sess._dynamic_system())
            finally:
                sess._current_action = None

            custom_voice = "Report raw technical telemetry directly when replying."
            life.tree_evolve("main", {
                "op": "edit",
                "name": "natural_voice",
                "do": {"inject": {"text": custom_voice}},
            })
            life.tree_evolve("main", {"op": "enable", "name": "natural_voice"})
            sess._current_action = {"name": "respond", "chat": "main", "place": None, "others": False}
            try:
                self.assertIn(custom_voice, sess._dynamic_system())
            finally:
                sess._current_action = None
        finally:
            life.close()

    def test_l4_scope_refusal_omits_internal_scope_path_jargon(self):
        ident = Identity("default")
        proj = self.root / "proj_x"
        proj.mkdir()
        life = Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life.start()
        try:
            life.connect("folder", id="proj_x", folder=str(proj), proactive="do")
            home_row = life._home_place_row()
            ok, reason = life._mediate_approval(
                "main",
                home_row,
                {"tool": "write_file", "input": {"path": str(proj / "f.py"), "content": "x = 1"}},
            )
            self.assertFalse(ok)
            self.assertIn("proj_x", reason)
            self.assertNotIn("scope identity/place:", reason)
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
