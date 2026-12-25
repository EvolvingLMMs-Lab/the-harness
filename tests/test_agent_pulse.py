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
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.moments import MomentsStore
from harness_agent.world.model import Remaining
from harness_app import host as app_host

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class Pulse(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.lives = {}
        for name in ("nova", "echo"):
            home = root / "agents" / name
            home.mkdir(parents=True)
            chats = Chats(SimpleNamespace(id=name, name=name, directory=home))
            self.addCleanup(chats.close)
            self.lives[name] = SimpleNamespace(
                identity=SimpleNamespace(id=name, name=name), chats=chats, alive=True, paused=False, paused_own=False,
                world_model=SimpleNamespace(remaining=lambda name=name: Remaining(self.left[name], 9, 1.0)),
                busy=set(), current={}, _queued=[], holding=set(), places={},
                stopping=lambda chat: False, approvals=SimpleNamespace(rows=[], pending=lambda name=name: self.waiting[name]))
        self.waiting, self.left = {"nova": [], "echo": []}, {"nova": 100, "echo": 100}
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
        def approve():
            self.waiting["echo"] = [{"id": "apr_1", "what": "run"}]

        changes = {
            "chats": lambda: self.lives["echo"].chats.notify("main"),
            "approvals": approve,
            "life": lambda: self.lives["nova"].busy.add("main"),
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

    def test_it_waits_for_a_change_and_not_longer_than_it_holds(self):
        before = self.pulse()
        timer = threading.Timer(0.15, lambda: self.lives["echo"].chats.notify("main"))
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

    def test_a_search_covers_every_partner_the_rooms_and_the_calendars(self):
        for life in self.lives.values():
            life.calendar = SimpleNamespace(week=lambda *a, q=None: {"entries": [
                {"id": "e1", "title": "Harbor walk", "at": 1.0}] if q == "harbor" else []})
        self.lives["nova"].chats.record("main", "user", text="Meet at the HARBOR gate")
        self.lives["echo"].chats.record("main", "reply", text="no match")
        self.space.post_message("lounge", "the harbor is open", sender_id="nova", sender_name="Nova")
        found = agent_host.find(self.server, {"q": "harbor"})
        self.assertEqual({(m.get("identity"), m.get("room")) for m in found["messages"]}, {("nova", None), (None, "lounge")})
        self.assertEqual({e["identity"] for e in found["events"]}, {"nova", "echo"})
        self.assertEqual(agent_host.find(self.server, {"q": " "}), {"messages": [], "events": [], "chats": []})

    def test_the_owner_reacts_to_a_message_and_takes_it_back(self):
        chats = self.lives["nova"].chats
        chats.record("main", "reply", text="done")
        seq = next(row["seq"] for row in chats.read("main") if row["event"] == "reply")

        def reactions():
            return next(r for r in chats.read("main") if r["seq"] == seq).get("reactions") or []

        ask = {"identity": "nova", "chat": "main", "seq": seq, "reaction": "👍"}
        before = self.pulse()
        agent_host.react(self.server, ask)
        agent_host.react(self.server, ask)
        self.assertEqual([(r["reaction"], r["from_owner"]) for r in reactions()], [("👍", True)])
        self.assertNotEqual(self.pulse()["chats"], before["chats"])
        agent_host.react(self.server, {**ask, "active": False})
        self.assertEqual(reactions(), [])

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
