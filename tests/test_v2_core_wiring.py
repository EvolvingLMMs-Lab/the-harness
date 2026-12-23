"""Identities on the new core inside the real `Service` and `Life`: the switch, the one world, the hand-over.

No model is called and nobody decides anything here: the driver is a fake that keeps what it is given and
does what a test tells it to. What is checked is that the wiring gives a driver what `CoreDriverPort` says,
and that an identity on the classic core never meets any of it.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from harness_agent import host
from harness_agent.memory import state
from harness_agent.places.world_substrate import BoundaryViolationError, WorldEvent
from harness_agent.runtime import core_life
from harness_agent.runtime.core_world import SharedWorld, WritableSystemFiles, owner_chat, refuse_writable
from harness_agent.runtime.life import Service

WAKE = {"kind": "wake", "ref_id": "w-1"}


def wait_for(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


class FakeDriver:
    """Keeps the records and the moments it is given. `at` is what `due` answers, `act` what `on_due` does."""

    def __init__(self, **given):
        self.given = given
        self.records: list[WorldEvent] = []
        self.moments: list[float] = []
        self.threads: set[str] = set()
        self.at: float | None = None
        self.asked = 0
        self.act = lambda driver, now: None
        self.closed = 0

    def on_record(self, event):
        self.threads.add(threading.current_thread().name)
        self.records.append(event)

    def due(self):
        at = self.at
        self.asked += 1
        return at

    def on_due(self, now):
        self.threads.add(threading.current_thread().name)
        self.moments.append(now)
        self.at = None
        self.act(self, now)

    def close(self):
        self.closed += 1

    def do(self, kind, action, args):
        obj = next(o for o in self.given["objects"].values() if o.spec().kind == kind)
        return self.given["substrate"].invoke_object(self.given["agent_id"], obj.spec().id, action, args, caused_by=WAKE)


class ServiceCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.data, self.home = Path(folder.name) / "data", Path(folder.name) / "home"
        env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.home), "HARNESS_DATA": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.drivers: dict[str, FakeDriver] = {}
        self.built: list[str] = []

        def make_driver(**given):
            self.built.append(given["agent_id"])
            self.drivers[given["agent_id"]] = FakeDriver(**given)
            return self.drivers[given["agent_id"]]

        core_life.set_driver_factory(make_driver)
        self.addCleanup(core_life.set_driver_factory, None)
        self.server = SimpleNamespace(server_address=("127.0.0.1", 0), token="t", app=None, background={},
                                      conversations=SimpleNamespace(resolve=lambda run: None))
        self.service = Service(self.server)
        self.server.background["agent"] = self.service
        self.addCleanup(self.service.close)

    def identity(self, name, core="v2", **settings):
        given = {f"agent.{k}": v for k, v in {"daily_calls": 1000 if core == "v2" else 0, **settings}.items()}
        return state.create(name, display=name.title(), soul="I like maps.", settings={"agent.core": core, **given})

    def life(self, name, core="v2", **settings):
        self.identity(name, core, **settings)
        return self.service.life(name)

    def driver(self, name="ada"):
        return self.drivers[name]

    def rows(self, life, chat="main"):
        return [r for r in life.chats.read(chat) if r["event"] in ("user", "reply")]

    def arrivals(self, kind):
        return [ev for ev in self.service.core_world().substrate.events_since(0)
                if ev.payload.get("exogenous_kind") == kind]


class TheSwitch(ServiceCase):
    def test_an_identity_is_on_the_classic_core_and_meets_nothing_of_the_new_one(self):
        old = state.create("old")
        self.assertEqual(old.settings()["core"], "classic")
        life = self.service.life("old")
        self.assertIsNone(life.core)
        self.assertNotIn("core", life.status())
        self.assertIsNone(self.service.app_world_object)
        self.assertIsNone(self.service.browser_world_object)
        self.assertFalse((self.data / "core").exists())
        self.assertEqual(self.built, [])

    def test_its_words_and_wakes_go_the_old_way_beside_a_new_one(self):
        old, new = self.life("old", "classic"), self.life("ada")
        self.assertIsNone(old.core)
        self.assertEqual(new.status()["core"], "v2")
        with mock.patch.object(type(old), "_submit") as submitted, \
                mock.patch.object(old.tree, "judge", wraps=old.tree.judge) as judged:
            host.say(self.server, {"identity": "old", "chat": "main", "text": "hello"})
        self.assertEqual([call.args[0].kind for call in submitted.call_args_list], ["owner"])
        self.assertTrue(judged.called)
        self.assertIn("old", [m["id"] for m in self.service.get_commons().members()])
        self.assertIn("commons", old.places)
        # What the owner said to the classic one is no record of the world the new one is in.
        self.assertEqual(self.arrivals("incoming_message"), [])
        self.assertIsNone(host._resolve_app_world_object(self.server, old))
        self.assertIsNone(host._resolve_substrate_for(self.server, old))
        self.assertIs(host._resolve_app_world_object(self.server, new), self.service.app_world_object)

    def test_switched_back_it_runs_as_before_with_what_it_had_waiting(self):
        self.identity("ada", "classic")
        kept = {"id": "job-1", "kind": "wake", "chat": "main", "why": ["reminder"], "whose": "own", "queued": 1.0}
        started = {**kept, "id": "job-2", "started": True}
        path = self.home / "agents" / "ada" / "life-state.json"
        state.save(path, {"queue": [kept, started], "waiting": {"main": [{"kind": "x", "scope": "world", "deferred": True}]}})
        tree = self.home / "agents" / "ada" / "tree"
        before = {p.relative_to(tree): p.read_bytes() for p in tree.rglob("*.json")}
        state.Identity("ada", create=False).set_setting("core", "v2")
        life = self.service.life("ada")
        self.assertIsNotNone(life.core)
        self.service.close_life("ada")
        saved = state.read(path, {})
        self.assertEqual(saved["queue"], [kept, started])
        self.assertEqual([e["kind"] for e in saved["waiting"]["main"]], ["x"])
        self.assertEqual({p.relative_to(tree): p.read_bytes() for p in tree.rglob("*.json")}, before)
        state.Identity("ada", create=False).set_setting("core", "classic")
        life = self.service.life("ada")
        self.assertIsNone(life.core)
        self.assertIn("commons", life.places)


class TheHandOver(ServiceCase):
    def test_the_driver_is_built_once_with_what_the_contract_names(self):
        life = self.life("ada")
        given = self.driver().given
        self.assertEqual(self.built, ["ada"])
        self.assertEqual(set(given), {"agent_id", "name", "self_description", "substrate", "topology", "field", "objects",
                                      "dynamics", "model", "state_dir", "clock"})
        self.assertEqual((given["name"], given["self_description"]), ("Ada", "I like maps."))
        world = self.service.core_world()
        self.assertIs(given["substrate"], world.substrate)
        self.assertEqual(set(given["objects"]), {"app", "terminal:ada", "browser:ada", "notebook:ada"})
        self.assertIsNot(given["dynamics"], life.tree.dynamics)
        self.assertTrue(Path(given["state_dir"]).is_relative_to(self.data / "core"))
        self.assertIs(self.service.life("ada"), life)
        self.assertEqual(self.built, ["ada"])

    def test_every_record_reaches_it_once_in_order_on_one_thread(self):
        self.life("ada")
        world, driver = self.service.core_world(), self.driver()
        first = world.last_seq

        def push(name):
            for n in range(20):
                world.substrate.emit_event(WorldEvent(seq=0, ts=time.time(), kind="object.exogenous", actor_id="",
                                                      source_id=name, outcome_key=str(n)))

        threads = [threading.Thread(target=push, args=(f"feed-{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        wait_for(lambda: len(driver.records) >= 80)
        self.assertEqual([ev.seq for ev in driver.records], list(range(first + 1, first + 81)))
        self.assertEqual(driver.threads, {"life-ada"})

    def test_it_is_evaluated_at_its_moment_and_not_otherwise(self):
        life = self.life("ada")
        driver = self.driver()
        substrate = self.service.core_world().substrate
        tick = WorldEvent(seq=0, ts=1.0, kind="object.exogenous", actor_id="", source_id="feed", outcome_key="x")
        substrate.emit_event(tick)
        wait_for(lambda: driver.records)
        self.assertEqual(driver.moments, [])  # no moment wanted
        driver.at = at = time.time() + 0.4
        substrate.emit_event(tick)
        wait_for(lambda: driver.moments)
        self.assertGreaterEqual(driver.moments[0], at)
        self.assertLess(driver.moments[0], at + 1.0)
        time.sleep(0.2)
        self.assertEqual(len(driver.moments), 1)
        # Asleep until midnight: nothing else plans a wake.
        planned = life._next_loop_wake_time(time.time())
        self.assertEqual(planned, life._next_day_rollover(time.time()))

    def test_a_moment_that_stays_is_served_once_until_something_changes(self):
        self.life("ada")
        driver = self.driver()
        # The loop asks when it plans, in the look the start wants, and when it plans again. Only after that
        # look is a moment set: before, the look could serve it and the push below serve it once more.
        wait_for(lambda: driver.asked >= 3)

        def stay(d, now):
            d.at = 1.0

        driver.act, driver.at = stay, 1.0
        push = WorldEvent(seq=0, ts=1.0, kind="object.exogenous", actor_id="", source_id="feed", outcome_key="x")
        self.service.core_world().substrate.emit_event(push)
        wait_for(lambda: driver.moments)
        time.sleep(0.2)
        self.assertEqual(len(driver.moments), 1)
        self.service.core_world().substrate.emit_event(push)
        wait_for(lambda: len(driver.moments) == 2)

    def test_what_it_does_comes_back_to_it_as_records_after_it_did_it(self):
        self.life("ada")
        driver = self.driver()
        seen = []

        def act(d, now):
            self.assertTrue(d.do("app", "publish_moment", {"text": "hi"}).ok)
            seen.append(len(d.records))

        driver.act, driver.at = act, 1.0
        self.service.core_world().app.ingest_incoming_moment(sender_id="owner", text="wake up")
        wait_for(lambda: [ev for ev in driver.records if ev.action == "publish_moment"])
        self.assertFalse([ev for ev in driver.records[: seen[0]] if ev.actor_id == "ada"])

    def test_paused_it_is_told_and_not_evaluated(self):
        life = self.life("ada")
        driver = self.driver()
        life.pause()
        driver.at = 1.0
        host.say(self.server, {"identity": "ada", "text": "are you there?"})
        wait_for(lambda: driver.records)
        time.sleep(0.1)
        self.assertEqual(driver.moments, [])
        life.resume()
        wait_for(lambda: driver.moments)

    def test_told_to_do_nothing_of_its_own_it_is_evaluated_only_after_the_owner_spoke_to_it(self):
        self.life("ada", proactive="off")
        driver = self.driver()
        driver.at = 1.0
        host.moments(self.server, {"op": "publish", "text": "a sunset"})
        wait_for(lambda: driver.records)
        time.sleep(0.1)
        self.assertEqual(driver.moments, [])
        host.say(self.server, {"identity": "ada", "text": "are you there?"})
        wait_for(lambda: driver.moments)

    def test_nothing_of_the_classic_core_runs_for_it(self):
        entered = []

        def never(name):
            return lambda *a, **k: entered.append(name)

        with mock.patch.multiple("harness_agent.runtime.life.Life", _tick=never("tick"), _route=never("route"),
                                 _answer=never("answer"), _work=never("work"), _event=never("event"),
                                 _maybe_orient=never("orient"), _world_v2_tick=never("world_v2")), \
                mock.patch("harness_agent.tree.reactions.Tree.judge", never("judge")), \
                mock.patch("harness_agent.tree.reactions.Tree.judge_situations", never("situations")):
            life = self.life("ada")
            host.say(self.server, {"identity": "ada", "text": "hello"})
            life.wake("main", "a reminder")
            life.tell("some-place", {"type": "folder.changed", "data": {}})
            life._external_look()
            life._reset("2001-01-01")
            wait_for(lambda: self.driver().records)
            time.sleep(0.1)
            self.service.close_life("ada")
        self.assertEqual(entered, [])
        self.assertEqual((life.workers, life.sessions, life.places), ({}, {}, {}))
        with self.assertRaises(ValueError):
            life.compact("main")

    def test_closed_it_leaves_no_thread_and_no_process_and_what_was_stopped_is_recorded(self):
        self.life("ada")
        driver = self.driver()
        began = threading.Event()

        def act(d, now):
            d.do("terminal", "start_background", {"argv": [sys.executable, "-c", "import time; time.sleep(60)"]})
            began.set()
            d.do("terminal", "run_command", {"argv": [sys.executable, "-c", "import time; time.sleep(60)"]})

        driver.act, driver.at = act, 1.0
        self.service.core_world().app.ingest_incoming_moment(sender_id="owner", text="go")
        self.assertTrue(began.wait(10))
        world = self.service.core_world()
        time.sleep(0.5)
        started = time.monotonic()
        self.service.close_life("ada")
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(driver.closed, 1)
        self.assertFalse([t.name for t in threading.enumerate() if t.name.startswith(("life-ada", "terminal-"))])
        mine = [ev for ev in world.substrate.events_since(0) if ev.source_id == "terminal:ada"]
        start = next(ev for ev in mine if ev.action == "start_background")
        stopped = next(ev for ev in mine if ev.kind == "object.stopped")
        self.assertEqual(stopped.caused_by, {"kind": "event", "ref_id": start.event_id})
        self.assertIn("run_command", [ev.action for ev in mine])
        self.assertEqual(world.residents(), ())

    def test_without_its_driver_it_does_not_start_and_the_others_do(self):
        core_life.set_driver_factory(None)
        self.identity("ada")
        self.identity("old", "classic")
        with mock.patch.object(core_life, "DRIVER_FACTORY", "harness_agent.runtime.no_such_driver:make_driver"):
            self.service.start()
        self.assertIn("no_such_driver", self.service.errors["ada"])
        self.assertTrue(self.service.life("old").alive)
        self.assertEqual(self.service.core_world().residents(), ())


class TheOwner(ServiceCase):
    def test_a_message_is_one_row_and_one_arrival_and_no_turn(self):
        life = self.life("ada")
        answer = host.say(self.server, {"identity": "ada", "text": "hello"})
        rows, arrived = self.rows(life), self.arrivals("incoming_message")
        self.assertEqual([(r["text"], r["id"]) for r in rows], [("hello", answer["message_id"])])
        self.assertEqual([(ev.payload["message_id"], ev.payload["sender_id"], ev.payload["chat_id"]) for ev in arrived],
                         [(answer["message_id"], "owner", owner_chat("ada"))])
        self.assertEqual(set(arrived[0].vis), {"owner", "ada"})
        self.assertEqual(arrived[0].payload["data"], {"wrote": [answer["message_id"]], "wrote_in": f"chat:{owner_chat('ada')}"})
        self.assertFalse(list((life.chats.root / "main").glob("pending_msg_meta.json")))
        wait_for(lambda: arrived[0].event_id in [ev.event_id for ev in self.driver().records])

    def test_a_message_that_does_not_come_through_the_page_is_the_same(self):
        life = self.life("ada")
        life.say("main", "from the terminal")
        self.assertEqual([r["text"] for r in self.rows(life)], ["from the terminal"])
        self.assertEqual([ev.payload["text"] for ev in self.arrivals("incoming_message")], ["from the terminal"])

    def test_what_the_agent_says_is_one_row_a_bubble_where_the_page_shows_it(self):
        life = self.life("ada")
        host.say(self.server, {"identity": "ada", "text": "hello"})
        sent = self.driver().do("app", "send_burst", {"chat_id": "main", "bubbles": ["hi", "how are you"]})
        self.assertEqual(sent.data["chat_id"], owner_chat("ada"))
        rows = [r for r in self.rows(life) if r["event"] == "reply"]
        self.assertEqual([(r["text"], r["burst_index"], r["sender"]) for r in rows], [("hi", 0, "ada"), ("how are you", 1, "ada")])
        self.assertEqual(len({r["burst_id"] for r in rows}), 1)
        contact = self.service.core_world().app.view("ada")["contacts"]["owner"]["direct"]
        self.assertEqual((contact["dm_chat_id"], contact["last_message_excerpt"]), (owner_chat("ada"), "how are you"))
        said = self.service.core_world().app.read_chat_messages(owner_chat("ada"))
        self.assertEqual([(m["sender_id"], m["text"]) for m in said], [("owner", "hello"), ("ada", "hi"), ("ada", "how are you")])
        reacted = self.driver().do("app", "react", {"chat_id": owner_chat("ada"), "reaction": "+1", "message_id": said[0]["id"]})
        self.assertTrue(reacted.ok)

    def test_a_like_a_comment_and_a_post_arrive_once_from_one_owner(self):
        self.life("ada")
        posted = self.driver().do("app", "publish_moment", {"text": "a map"})
        mid = posted.data["moment_id"]
        host.moments(self.server, {"op": "like", "moment_id": mid})
        host.moments(self.server, {"op": "like", "moment_id": mid})  # there already
        host.moments(self.server, {"op": "like", "moment_id": mid, "liked": False})
        host.moments(self.server, {"op": "comment", "moment_id": mid, "text": "nice"})
        own = host.moments(self.server, {"op": "publish", "text": "mine"})["moment"]["id"]
        stored = self.service.core_world().app.moments.get_moment(mid)
        self.assertEqual([c["text"] for c in stored["comments"]], ["nice"])
        likes, comments, posts = (self.arrivals(f"incoming_moment{k}") for k in ("_like", "_comment", ""))
        self.assertEqual([ev.payload["data"] for ev in likes], [{"wrote": [f"like:{mid}:owner"], "wrote_in": mid}])
        cid = stored["comments"][0]["id"]
        self.assertEqual([ev.payload["data"] for ev in comments], [{"wrote": [cid], "wrote_in": mid}])
        self.assertEqual([ev.payload["data"] for ev in posts], [{"wrote": [own]}])
        for ev in (*likes, *comments, *posts):
            self.assertEqual((ev.actor_id, ev.payload["sender_id"], ev.caused_by["kind"]), ("", "owner", "exogenous"))
        # The owner answered what ada left: the third reading of the App is no longer zero.
        world = self.service.core_world()
        world.refresh(time.time())
        self.assertEqual(world.field.vector("app")["follow_up"], 1.0)

    def test_the_owner_is_nobody_who_acts_on_the_app(self):
        self.life("ada")
        world = self.service.core_world()
        with self.assertRaises(BoundaryViolationError):
            world.substrate.invoke_object("owner", "app", "publish_moment", {"text": "x"}, caused_by=WAKE)
        with self.assertRaises(ValueError):
            world.join(SimpleNamespace(id="owner"), None)


class TwoInOneWorld(ServiceCase):
    def test_they_read_the_same_world_and_each_has_a_space_of_its_own(self):
        self.life("ada")
        self.life("bo")
        ada, bo = self.driver("ada").given, self.driver("bo").given
        for shared in ("substrate", "topology", "field"):
            self.assertIs(ada[shared], bo[shared])
        self.assertIs(ada["objects"]["app"], bo["objects"]["app"])
        self.assertTrue(self.driver("ada").do("terminal", "write_file", {"path": "a.txt", "content": "mine"}).ok)
        self.assertTrue((self.home / "agents" / "ada" / "workspace" / "a.txt").is_file())
        self.assertEqual(self.driver("bo").do("terminal", "list_files", {}).data["entries"], [])
        theirs = (self.home / "agents" / "ada" / "workspace" / "a.txt").as_uri()
        with self.assertRaises(BoundaryViolationError):
            self.driver("bo").do("terminal", "read_file", {"path": theirs})
        self.assertFalse(self.driver("bo").do("browser", "self_browse", {"op": "open_local", "path": theirs}).ok)
        self.assertTrue(self.driver("ada").do("browser", "self_browse", {"op": "open_local", "path": "a.txt"}).ok)
        with self.assertRaises(BoundaryViolationError):
            bo["substrate"].invoke_object("bo", "terminal:ada", "list_files", {}, caused_by=WAKE)
        world = self.service.core_world()
        world.refresh(time.time())
        seen = {n: self.driver(n).given["field"].broadcast_of("app") for n in ("ada", "bo")}
        self.assertEqual(seen["ada"], seen["bo"])

    def test_what_is_said_to_one_is_visible_to_that_one(self):
        ada, bo = self.life("ada"), self.life("bo")
        host.say(self.server, {"identity": "ada", "text": "a secret"})
        self.driver("ada").do("app", "send_burst", {"chat_id": "main", "bubbles": ["one", "two"]})
        self.assertEqual(self.rows(bo), [])
        self.assertEqual(len(self.rows(ada)), 3)
        world = self.service.core_world()
        for ev in world.substrate.events_since(0, actor_id="bo"):
            self.assertNotIn("secret", json.dumps(ev.to_dict()))
            self.assertNotIn("dm:owner:ada", json.dumps(ev.to_dict()))
        self.assertNotIn("secret", json.dumps(world.app.view("bo")))
        world.refresh(time.time())
        near = [n.node_id for n in world.topology.expose_neighbors("app", 50, time.time(), vis_filter="bo")]
        self.assertNotIn(f"chat:{owner_chat('ada')}", near)
        with self.assertRaises(BoundaryViolationError):
            self.driver("bo").do("app", "send_message", {"chat_id": owner_chat("ada"), "text": "me too"})

    def test_they_can_talk_to_each_other_and_not_to_who_is_not_there(self):
        self.life("ada")
        self.life("bo")
        self.life("old", "classic")
        sent = self.driver("ada").do("app", "send_message", {"peer_id": "bo", "text": "hey"})
        back = self.driver("bo").do("app", "send_message", {"chat_id": "dm:ada:bo", "text": "hey you"})
        self.assertEqual({sent.data["chat_id"], back.data["chat_id"]}, {"dm:ada:bo"})
        said = self.service.core_world().app.read_chat_messages("dm:ada:bo")
        self.assertEqual([m["sender_id"] for m in said], ["ada", "bo"])
        contacts = self.service.core_world().app.view("ada")["contacts"]
        self.assertEqual({c: contacts[c]["channel_bounds"]["can_dm"] for c in ("owner", "bo", "old")},
                         {"owner": True, "bo": True, "old": False})
        with self.assertRaises(ValueError):
            self.driver("ada").do("app", "send_message", {"peer_id": "old", "text": "hey"})


class TheWorld(ServiceCase):
    def test_a_restart_reads_the_same_from_the_records(self):
        self.life("ada")
        for n in range(6):
            host.say(self.server, {"identity": "ada", "text": f"message {n}"})
            self.driver().do("app", "send_message", {"chat_id": "main", "text": f"answer {n}"})
        world = self.service.core_world()
        at = time.time()
        world.refresh(at)
        before, near = world.field.to_dict(), world.topology.transition_matrix(at)
        self.assertGreater(before["objects"]["app"]["h_exo"], 0.0)
        self.assertGreater(before["objects"]["app"]["windows"], 0)
        last = world.last_seq
        self.service.close()
        again = SharedWorld(self.data / "core", commons=None, clock=time.time)
        self.addCleanup(again.close)
        after = again.field.to_dict()["objects"]["app"]
        kept = ("empowerment", "h_exo", "windows", "window_exo", "window_actions")
        self.assertEqual({k: after[k] for k in kept}, {k: before["objects"]["app"][k] for k in kept})
        self.assertGreaterEqual(again.last_seq, last)
        self.assertEqual(again.topology.transition_matrix(at)["app"], near["app"])

    def test_one_process_has_it(self):
        world = SharedWorld(self.data / "core", commons=None)
        self.addCleanup(world.close)
        with self.assertRaises(BlockingIOError):
            SharedWorld(self.data / "core", commons=None)

    def test_it_does_not_start_with_its_files_where_an_agent_can_write(self):
        inside = self.data / "core" / "world" / "bo"
        identity = self.identity("ada")
        self.identity("bo", workspace_path=str(inside))
        self.service.start()
        self.assertIn("WritableSystemFiles", self.service.errors["bo"])
        self.assertEqual(self.built, ["ada"])
        workspace = identity.workspace_dir()
        for system, writable in ((workspace / "x", workspace), (workspace, workspace), (workspace.parent, workspace)):
            with self.subTest(system=system), self.assertRaises(WritableSystemFiles):
                refuse_writable([system], [writable])
        refuse_writable([self.data / "core" / "world"], [workspace])

    def test_everything_it_keeps_is_under_the_data_folder_and_out_of_the_workspaces(self):
        self.life("ada")
        self.driver().do("terminal", "list_files", {})
        self.driver().do("app", "set_presence", {"text": "here"})
        self.service.close()
        self.assertEqual(list((self.home / "agents" / "ada" / "workspace").iterdir()), [])
        names = {p.relative_to(self.data / "core").as_posix() for p in (self.data / "core").rglob("*") if p.is_file()}
        self.assertLessEqual({"world/events.jsonl", "world/world_kernel.json", "world/topology_state.json",
                              "world/field_state.json", "objects/terminal-ada.json", "objects/app/app_state.json"}, names)


class TheLimits(ServiceCase):
    REPORTED = {"total_cost_usd": 0.5}

    def test_a_call_counts_against_both_limits_and_both_refuse_the_next(self):
        for name, settings in (("ada", {"daily_calls": 2}), ("bo", {"daily_budget": 1.0})):
            with self.subTest(name=name):
                life = self.life(name, **settings)
                core = life.core
                for _ in range(2):
                    core._may_call()
                    core._called(self.REPORTED, 3.0, None)
                self.assertEqual(life.identity.account().day()["unpriced_calls"], 2)
                self.assertEqual(core.spent_today()["cost_usd"], 1.0)
                self.assertEqual(life.may_wake("own"), "asleep")
                with self.assertRaises(core_life.SpendingLimit):
                    core._may_call()
                wait_for(lambda life=life: life.status()["asleep"])

    def test_with_today_s_limit_used_up_no_moment_is_served_until_there_is_quota_again(self):
        core = self.life("ada", daily_calls=1).core
        driver = self.driver()
        core._called(self.REPORTED, 3.0, None)
        driver.at = 1.0
        host.say(self.server, {"identity": "ada", "text": "are you there?"})
        wait_for(lambda: driver.records)
        time.sleep(0.1)
        self.assertEqual(driver.moments, [])
        core.identity.set_setting("daily_calls", 5)
        host.say(self.server, {"identity": "ada", "text": "and now?"})
        wait_for(lambda: driver.moments)
        rows = [json.loads(line) for line in (core.resident.state_dir / "limits.jsonl").read_text().splitlines()]
        self.assertEqual([row["daily_calls"] for row in rows], [1, 5])

    def test_without_a_finite_limit_of_calls_nothing_goes(self):
        core = self.life("ada", daily_calls=0).core
        driver = self.driver()
        driver.at = 1.0
        host.say(self.server, {"identity": "ada", "text": "are you there?"})
        wait_for(lambda: driver.records)
        time.sleep(0.1)
        self.assertEqual(driver.moments, [])
        with self.assertRaises(core_life.SpendingLimit):
            core._may_call()
        core.identity.set_setting("daily_calls", 3)
        host.say(self.server, {"identity": "ada", "text": "and now?"})
        wait_for(lambda: driver.moments)

    def test_the_capacity_follows_the_identity_s_limits(self):
        core = self.life("ada", daily_calls=24).core
        at = time.time()
        core._sync_capacity(at)
        left = max(3600.0, core.life._next_day_rollover(at) - at)
        self.assertAlmostEqual(core.dynamics.capacity_rate, 24 / left, places=6)
        core._called(self.REPORTED, 3.0, None)
        core._sync_capacity(at)
        self.assertAlmostEqual(core.dynamics.capacity_rate, 23 / left, places=6)
        core.identity.set_setting("daily_calls", 48)
        wait_for(lambda: core.dynamics.capacity_rate > 40 / left)

    def test_a_failed_call_counts_and_one_that_never_started_does_not(self):
        core = self.life("ada").core
        core._called({}, 1.0, RuntimeError("no answer"))
        core._called({}, 0.0, FileNotFoundError("claude"))
        self.assertEqual(core.identity.account().day()["calls"], 1)


if __name__ == "__main__":
    unittest.main()
