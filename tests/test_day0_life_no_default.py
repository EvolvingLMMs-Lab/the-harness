from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness_agent import host
from harness_agent.memory import state


class _FakeLife:
    def __init__(self, ident_id: str, *, paused: bool = False, busy: set[str] | None = None):
        self.identity = SimpleNamespace(id=ident_id, name=ident_id)
        self.alive = True
        self.paused = paused
        self.busy = set(busy or ())
        self.approvals = SimpleNamespace(notifications=lambda after=0: [])

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False


class TestDay0LifeNoDefaultCreation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="harness-day0-life-")
        self.home = Path(self._tmp.name) / "home"
        self.data = Path(self._tmp.name) / "data"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.home),
                "HARNESS_DATA": str(self.data),
            },
            clear=False,
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_tray_endpoints_do_not_create_default_when_no_identities_exist(self) -> None:
        server = SimpleNamespace(background={"agent": SimpleNamespace(lives={}, active=lambda: [])})

        self.assertEqual(state.identities(), [])

        life_res = host.life(server, {})
        self.assertFalse(life_res["alive"])
        self.assertFalse(life_res["paused"])
        self.assertIsNone(life_res["identity"])
        self.assertEqual(state.identities(), [])
        self.assertFalse((self.home / "agents" / "default").exists())

        pause_res = host.pause(server, {})
        self.assertFalse(pause_res["paused"])
        self.assertEqual(state.identities(), [])

        resume_res = host.resume(server, {})
        self.assertFalse(resume_res["paused"])
        self.assertEqual(state.identities(), [])

        notif_res = host.notifications(server, {})
        self.assertEqual(notif_res, {"notifications": []})
        self.assertEqual(state.identities(), [])

    def test_tray_endpoints_aggregate_multiple_identities_without_current(self) -> None:
        state.create("alpha", display="Alpha")
        state.create("beta", display="Beta")
        current_file = state.agents_root() / ".current"
        if current_file.exists():
            current_file.unlink()

        a = _FakeLife("alpha", paused=False, busy={"main"})
        b = _FakeLife("beta", paused=True, busy={"maintenance"})
        service = SimpleNamespace(lives={"alpha": a, "beta": b}, active=lambda: [a, b])
        server = SimpleNamespace(background={"agent": service})

        res = host.life(server, {})
        self.assertTrue(res["alive"])
        self.assertFalse(res["paused"])
        self.assertEqual(res["busy"], ["main"])

        paused = host.pause(server, {})
        self.assertTrue(paused["paused"])
        self.assertTrue(a.paused and b.paused)

        resumed = host.resume(server, {})
        self.assertFalse(resumed["paused"])
        self.assertFalse(a.paused or b.paused)


if __name__ == "__main__":
    unittest.main()
