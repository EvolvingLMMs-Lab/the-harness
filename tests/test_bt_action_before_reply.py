"""Contract tests for preventing empty-promise reply turns:
1. `action_before_reply` soft Behavior Tree inject seed node is present on `agent/ghost-bot`,
   strictly absent from `t_min`, and listed in `SEED_NODE_NAMES`.
2. Static system prompts across Legacy, Native Tools, and ACP (`native_agent=True`) backends
   all state that a plain-text reply ends the turn, while the behavioral guidance is delivered
   once via the Behavior Tree (never duplicated in static prompts).
3. `action_before_reply` fires for private `respond` and `wake` turns across all 3 backends,
   and stays suppressed in shared multi-participant spaces (`others=True`) so private tool names
   never leak.
4. Disabling or editing `action_before_reply` via `tree_evolve` immediately updates turn context.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "tests"), str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from harness_agent.tree.tree_git import SEED_NODE_NAMES

from harness import settings as harness_settings


class _DummyChat:
    model = "stub-offline"

    def complete(self, system, messages, **_kw):
        return {"text": "ok"}


class TestBtActionBeforeReply(unittest.TestCase):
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

    def test_action_before_reply_seed_node_and_prompt_parity(self):
        self.assertIn("action_before_reply", SEED_NODE_NAMES)
        ident = Identity("default")
        life = Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life.start()
        try:
            # 1. Present as a soft inject leaf on agent/ghost-bot, absent on t_min.
            node = life.tree.node("action_before_reply")
            self.assertIsNotNone(node)
            self.assertEqual(node["invariant"], "soft")
            self.assertEqual(node["kind"], "leaf")
            self.assertIn("inject", node["do"])

            life.tree.git_checkout("t_min")
            self.assertIsNone(life.tree.node("action_before_reply"))
            life.tree.git_checkout("agent/ghost-bot")
            self.assertIsNotNone(life.tree.node("action_before_reply"))

            # 2. All 3 backends state plain-text reply ends the turn in static prompt,
            #    and inject `action_before_reply` exactly once via BT on private respond/wake.
            sess = life._session("main")
            bt_marker = "A plain-text reply ends this turn immediately."
            for run_stub in (
                type("LegacyRun", (), {"native_agent": False, "uses_native_tools": False})(),
                type("NativeToolsRun", (), {"native_agent": False, "uses_native_tools": True})(),
                type("AcpRun", (), {"native_agent": True, "uses_native_tools": False})(),
            ):
                sess._task_run = run_stub
                static_sys = sess._static_system()
                self.assertIn("end the turn", static_sys)
                self.assertNotIn(bt_marker, static_sys)
                for job_kind, act_name in (("owner", "respond"), ("wake", "wake")):
                    sess._job_kind = job_kind
                    sess._current_action = {"name": act_name, "chat": "main", "place": None, "others": False}
                    try:
                        dyn = sess._dynamic_system()
                        self.assertEqual(
                            dyn.count(bt_marker),
                            1,
                            f"expected single BT injection for {type(run_stub).__name__}/{act_name}",
                        )
                        self.assertIn("life__intend(in_minutes=0", dyn)
                        self.assertIn("life__calendar", dyn)
                    finally:
                        sess._current_action = None

            # 3. Shared multi-participant space (chat_others=True) suppresses private action_before_reply.
            life.chats.ensure("shared-room", kind="place", title="Shared Room", thing="room:1", place="room")
            shared_sess = life._session("shared-room")
            shared_sess._task_run = type("AcpRun", (), {"native_agent": True, "uses_native_tools": False})()
            shared_sess._job_kind = "wake"
            shared_sess._current_action = {"name": "respond", "chat": "shared-room", "place": "room", "others": True}
            try:
                dyn_shared = shared_sess._dynamic_system()
                self.assertNotIn(bt_marker, dyn_shared)
                self.assertNotIn("life__intend", dyn_shared)
            finally:
                shared_sess._current_action = None

            # 4. Disabling or editing via tree_evolve immediately updates turn context.
            life.levels["main"] = "owner"
            life.tree_evolve("main", {"op": "disable", "name": "action_before_reply"})
            sess._job_kind = "owner"
            sess._current_action = {"name": "respond", "chat": "main", "place": None, "others": False}
            try:
                self.assertNotIn(bt_marker, sess._dynamic_system())
            finally:
                sess._current_action = None

            custom_rule = "Always verify tool execution before concluding a turn."
            life.tree_evolve("main", {
                "op": "edit",
                "name": "action_before_reply",
                "do": {"inject": {"text": custom_rule}},
            })
            life.tree_evolve("main", {"op": "enable", "name": "action_before_reply"})
            sess._current_action = {"name": "respond", "chat": "main", "place": None, "others": False}
            try:
                self.assertIn(custom_rule, sess._dynamic_system())
            finally:
                sess._current_action = None
        finally:
            life.close()


if __name__ == "__main__":
    unittest.main()
