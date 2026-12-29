"""One held request tells a frontend what changed, and a post's picture has an address of its own."""
from __future__ import annotations

import base64
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/app", "packages/external-agents"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent import host as agent_host
from harness_agent.places.chats import Chats
from harness_agent.memory import state
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.moments import MomentsStore
from harness_agent.world.model import Remaining
from harness_app import host as app_host

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class Pulse(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = root = Path(folder.name)
        self.lives, self.live = {}, {}
        for name in ("nova", "echo"):
            home = root / "agents" / name
            home.mkdir(parents=True)
            chats = Chats(SimpleNamespace(id=name, name=name, directory=home))
            self.lives[name] = SimpleNamespace(
                identity=SimpleNamespace(id=name, name=name, directory=home), chats=chats, alive=True, problem=None,
                state=lambda: "running", entering=list, world_chat=SimpleNamespace(stopping=lambda chat: False, live=self.live.get),
                world_model=SimpleNamespace(remaining=lambda name=name: Remaining(self.left[name], 9, 1.0)),
                consent=SimpleNamespace(stamp=lambda name=name: self.consent[name]), busy=[], places={})
            self.lives[name].executing = lambda life=self.lives[name]: bool(life.busy)
        self.consent = {"nova": ("a:0", 0), "echo": ("a:0", 0)}
        self.left = {"nova": 100, "echo": 100}
        self.space = CommonsSpace(root / "commons")
        self.moments = MomentsStore(root / "moments")
        self.server = SimpleNamespace(background={"agent": SimpleNamespace(
            active=lambda: list(self.lives.values()), life=self.lives.get, get_commons=lambda: self.space)},
            _w2a_moments_store=self.moments)
        for patch in (mock.patch.object(agent_host, "_life", lambda server, body: self.lives[body["identity"]]),
                      mock.patch.object(agent_host, "PULSE_STEP_SEC", 0.02)):
            patch.start()
            self.addCleanup(patch.stop)

    def pulse(self, seen=""):
        return agent_host.pulse(self.server, {"identity": "nova", "seen": seen})

    def test_each_change_moves_its_own_part_only(self):
        changes = {
            "chats": lambda: self.lives["echo"].chats.notify(),
            "life": lambda: setattr(self.lives["nova"], "busy", ["main"]),
            "consent": lambda: self.consent.update(echo=("b:0", 1)),
            "accessories": lambda: (self.lives["echo"].identity.directory / state.ACCESSORIES).write_text("[]"),
            "moments": lambda: self.moments.publish(actor_id="nova", text="hello"),
            "commons": lambda: self.space.post_message("lounge", "hi", sender_id="nova", sender_name="Nova"),
        }
        for part, change in changes.items():
            before = self.pulse()
            change()
            after = self.pulse(before["token"])
            moved = [key for key in changes if after[key] != before[key]]
            self.assertEqual(moved, [part])
        self.left["echo"] = 0
        self.assertEqual(self.pulse()["out_of_quota"], ["echo"])

    def test_what_every_agent_does_now(self):
        before = self.pulse()
        self.assertEqual(before["doing"], {"nova": ["running", False], "echo": ["running", False]})
        self.lives["echo"].busy, self.live["main"] = ["quiet", "main"], {"since": 5, "work": 2, "made": 0}
        after = self.pulse(before["token"])
        self.assertEqual(after["doing"]["echo"], ["running", True])
        self.assertEqual(agent_host.doing(self.server, {})["agents"], {
            "nova": {"state": "running", "problem": None, "busy": False, "live": None},
            "echo": {"state": "running", "problem": None, "busy": True, "live": {"since": 5, "work": 2, "made": 0}}})

    def test_what_the_person_is_called(self):
        with mock.patch("harness_agent.memory.state.agents_root", return_value=self.root / "agents"):
            self.assertEqual(agent_host.owner(self.server, {}), {"name": ""})
            self.assertEqual(agent_host.owner(self.server, {"name": " Lin "}), {"name": "Lin"})
            self.assertEqual(agent_host.owner(self.server, {}), {"name": "Lin"})
            self.assertEqual(agent_host.owner(self.server, {"name": ""}), {"name": ""})  # nobody says any more
            self.assertEqual(agent_host.owner(self.server, {}), {"name": ""})

    def test_it_waits_for_a_change_and_not_longer_than_it_holds(self):
        before = self.pulse()
        timer = threading.Timer(0.15, lambda: self.lives["echo"].chats.notify())
        started = time.monotonic()
        timer.start()
        after = self.pulse(before["token"])
        self.assertNotEqual(after["token"], before["token"])
        self.assertGreaterEqual(time.monotonic() - started, 0.1)
        with mock.patch.object(agent_host, "PULSE_HOLD_SEC", 0.1):
            self.assertEqual(self.pulse(after["token"])["token"], after["token"])

    def test_a_picture_is_read_once_from_its_own_address(self):
        uri = "data:image/png;base64," + base64.b64encode(PNG).decode()
        self.moments.publish(actor_id="nova", text="", media=[{"kind": "image", "uri": uri}])
        with mock.patch.object(app_host, "_agent", lambda name: getattr(agent_host, name)):
            timeline = app_host.moments(self.server, {})
            address = timeline["moments"][0]["media"][0]["uri"]
            self.assertRegex(address, r"^/api/app/moment_media\?name=[^/&]+\.png$")
            data, mime, headers = app_host.moment_media(self.server, {"name": address.split("=")[1]})
        self.assertEqual((data, mime), (PNG, "image/png"))
        self.assertIn("immutable", dict(headers)["Cache-Control"])
        with self.assertRaises(agent_host.Problem):
            agent_host.moment_media(self.server, {"name": "../moments.json"})

    def test_only_what_one_wrote_can_be_deleted(self):
        mine = self.moments.publish("owner", text="mine")["moment_id"]
        theirs = self.moments.publish("nova", text="theirs")["moment_id"]
        comment = self.moments.comment("owner", theirs, "nice")["comment"]["id"]
        foreign = self.moments.comment("nova", theirs, "thanks")["comment"]["id"]
        with mock.patch.object(app_host, "_agent", lambda name: getattr(agent_host, name)):
            def act(op, **more):
                return app_host.moments(self.server, {"_write": True, "op": op, **more})

            for refused in ({"op": "delete", "moment_id": theirs},
                            {"op": "delete_comment", "moment_id": theirs, "comment_id": foreign}):
                with self.assertRaises(agent_host.Problem):
                    act(**refused)
            act("delete_comment", moment_id=theirs, comment_id=comment)
            act("delete", moment_id=mine)
        left = self.moments.list_moments(viewer="owner")["moments"]
        self.assertEqual([(m["id"], [c["id"] for c in m["comments"]]) for m in left], [(theirs, [foreign])])


if __name__ == "__main__":
    unittest.main()
