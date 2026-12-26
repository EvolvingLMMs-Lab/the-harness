"""A place that is a space (harness_agent.places.SpacePlace) follows its connection: the SDK's
test space, served in this process, restarts, goes away and comes back, or its serving process
ends; the place hears every entry after the last one it heard, and an action's outcome reaches
the model as the space gave it."""
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from urllib.parse import urlparse

import helpers  # noqa: F401  (source paths)

from agent_space import generate_key
from agent_space.testing.test_space import create_test_space

from harness.core.procs import ProcessTree
from harness.space.environment import SpaceEnvironment
from harness_agent.places.places import SpacePlace


def wait_for(check, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError("timed out")


class TestSpace:
    """The SDK's test space on an event loop of its own thread; stopped and started again with
    the same key and record (`data`), at the same address or another one."""

    def __init__(self, *, data=None):
        self.data, self.key = data, generate_key()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.space, self.address = None, None
        self.address = self.start()

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(15)

    def start(self, address="ws://127.0.0.1:0", *, new=True):
        """Serve (a new instance of the space when `new`) at `address`; the address it listens at."""
        async def go():
            if new:
                self.space = create_test_space(data=self.data, key=self.key, grace=5)
            return (await self.space.listen(address)).address

        return self._run(go())

    def stop(self):
        self._run(self.space.close())

    def close(self):
        try:
            self.stop()
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
            self.loop.close()


class Told:
    """What the place tells the life, in order."""

    def __init__(self):
        self.entries, self.lock = [], threading.Lock()

    def __call__(self, place, entry):
        with self.lock:
            self.entries.append(entry)

    def of(self, kind, **data):
        with self.lock:
            return [e for e in self.entries if e.get("type") == kind
                    and all((e.get("data") or {}).get(k) == v for k, v in data.items())]


def entered(test, place, told):
    place.start()
    wait_for(lambda: place.online)
    test.addCleanup(place.close)
    return place


class FollowsItsConnection(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.space = TestSpace(data=self.folder.name)
        self.addCleanup(self.space.close)
        self.told = Told()

    def place(self, **timing):
        return entered(self, SpacePlace({"id": "t", "kind": "space", "address": self.space.address}, self.told,
                                        key=generate_key(), **{"act_timeout": 10, "reconnect_for": 5, "retry": 0.1,
                                                              **timing}), self.told)

    def other_adds(self, address):
        """Another participant adds to the counter (more than the place ever does): an entry the
        place should hear, with a value of its own."""
        other = SpaceEnvironment.connect(address, key=generate_key(), timeout=10)
        try:
            return other.attempt("test.add", {"n": 1000}, object="counter:1", timeout=10).result["value"]
        finally:
            other.close()

    def test_after_the_space_restarts_it_enters_again_and_hears_what_happened_meanwhile(self):
        place = self.place()
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["end"], "done")
        before = place.presence
        self.space.stop()
        wait_for(lambda: not place.online)
        # The space comes back somewhere else first: what another participant does there happens
        # before the place can be back.
        elsewhere = self.space.start()
        value = self.other_adds(elsewhere)
        self.space.start(self.space.address, new=False)
        wait_for(lambda: place.online)
        self.assertNotEqual(place.presence, before)
        self.assertEqual(place.presence, place.environment.participant.presence["presence"])
        wait_for(lambda: self.told.of("test.added", value=value))
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["end"], "done")
        # And from now on, what others do reaches it.
        later = self.other_adds(self.space.address)
        wait_for(lambda: self.told.of("test.added", value=later))
        kinds = [e["type"] for e in self.told.entries if e["type"].startswith("place.")]
        self.assertEqual(kinds[:3], ["place.online", "place.offline", "place.offline"])
        self.assertEqual(kinds[-1], "place.online")

    def test_a_space_that_does_not_come_back_in_time_is_connected_to_again(self):
        place = self.place(reconnect_for=0.3)
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["end"], "done")
        self.space.stop()
        wait_for(lambda: self.told.of("place.offline", reason="the space did not come back"))
        self.assertFalse(place.online)
        refused = place.act("test.add", {"n": 1}, "counter:1")   # at once, not after act_timeout
        self.assertEqual((refused["end"], refused["reason"]["code"]), ("refused", "closed"))
        elsewhere = self.space.start()
        value = self.other_adds(elsewhere)
        self.space.start(self.space.address, new=False)
        wait_for(lambda: place.online)
        wait_for(lambda: self.told.of("test.added", value=value))
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["end"], "done")

    def test_a_new_record_is_heard_from_its_start(self):
        place = self.place(reconnect_for=0.3)
        for _ in range(5):   # the place has heard further than the new record will reach
            place.act("test.add", {"n": 1}, "counter:1")
        self.space.stop()
        self.space.data, self.space.key = None, generate_key()   # another space: a record of its own
        elsewhere = self.space.start()
        value = self.other_adds(elsewhere)
        self.space.start(self.space.address, new=False)
        wait_for(lambda: place.online)
        wait_for(lambda: self.told.of("test.added", value=value))

    def test_what_came_after_a_position_is_heard_in_full_once_and_in_order(self):
        other = SpaceEnvironment.connect(self.space.address, key=generate_key(), timeout=10)
        self.addCleanup(other.close)
        start = other.position()
        for _ in range(20):
            other.attempt("test.add", {"n": 1}, object="counter:1", timeout=10)
        listener = SpaceEnvironment.connect(self.space.address, key=generate_key(), timeout=10)
        self.addCleanup(listener.close)
        heard = []
        listener.listen(heard.append, after=start)   # the backlog comes with the subscription's answer
        wait_for(lambda: len([e for e in heard if e["type"] == "test.added"]) == 20)
        seqs = [e["seq"] for e in heard]
        self.assertEqual(seqs, list(range(start[1] + 1, start[1] + 1 + len(seqs))))
        self.assertEqual(listener.position(), (listener.space, seqs[-1]))

    def test_a_dropped_connection_that_comes_back_keeps_its_presence(self):
        place = self.place()
        before = place.presence
        participant = place.environment.participant
        participant._loop.call_soon_threadsafe(participant.participant.drop)   # as a network failure would
        wait_for(lambda: self.told.of("place.offline", reason="the connection to the space dropped"))
        wait_for(lambda: place.online)
        self.assertEqual(place.presence, before)
        self.assertEqual(place.act("test.toggle", None, "lamp:1")["end"], "done")


class Outcomes(unittest.TestCase):
    def setUp(self):
        self.space = TestSpace()
        self.addCleanup(self.space.close)
        self.told = Told()
        self.place = entered(self, SpacePlace({"id": "t", "kind": "space", "address": self.space.address},
                                              self.told, key=generate_key(), act_timeout=0.5, retry=0.1),
                             self.told)

    def test_the_outcome_is_the_one_the_space_gave(self):
        refused = self.place.act("test.pack", {"balls": ["ball:2", "ball:nowhere"]}, "box:1")
        self.assertEqual(refused["end"], "refused")
        self.assertEqual(refused["reason"], {"code": "test.no_such_thing", "text": "there is no ball:nowhere"})
        broken = self.place.act("test.pack", {"balls": ["ball:2", "ball:3"]}, "box:1")
        self.assertEqual(broken["reason"]["code"], "constraint")
        self.assertEqual(broken["reason"]["data"], {"constraint": "test.capacity"})
        self.assertIn("more than its capacity", broken["reason"]["text"])
        done = self.place.act("test.toggle", None, "lamp:1")
        self.assertEqual((done["end"], done["result"]), ("done", {"on": True}))
        self.assertIsInstance(done["seq"], int)
        self.assertTrue(done["id"])
        self.assertNotIn("type", done)

    def test_an_outcome_that_does_not_come_in_time_is_unknown_and_told_when_it_comes(self):
        started = time.monotonic()
        waited = self.place.act("test.wait", {"seconds": 1.5})
        self.assertLess(time.monotonic() - started, 1.4)
        self.assertEqual(waited["end"], "unknown")
        self.assertEqual(waited["reason"]["code"], "harness.no_outcome")
        self.assertIn("may still finish", waited["reason"]["text"])
        self.assertIn(waited["id"], waited["reason"]["text"])
        self.assertIn("finished", waited["unconfirmed"])
        late = wait_for(lambda: [e for e in self.told.of("asp.outcome", id=waited["id"]) if e.get("verb") == "test.wait"])
        self.assertEqual((late[0]["end"], late[0]["data"]["result"]), ("done", {"waited": 1.5}))
        self.assertEqual(late[0]["source"], f"presence/{self.place.presence}")
        # It was sent once, under its own ID.
        record = self.place.environment.participant.record(timeout=10)["entries"]
        self.assertEqual(len([e for e in record if e.get("type") == "asp.act"
                              and (e.get("data") or {}).get("verb") == "test.wait"]), 1)

class TheCallers(unittest.TestCase):
    """The model's act tool (Life.act), a reply's record and an approval sent to a channel
    take the outcome as the place gives it."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        environment = unittest.mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name,
                                                            "HARNESS_DATA": self.folder.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_models_act_tool_gets_the_outcome_as_the_space_gave_it(self):
        from harness.runtime.decision.model import ScriptedChat
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        space = TestSpace()
        self.addCleanup(space.close)
        life = Life(Identity("default"), model=lambda: ScriptedChat([]), tasks=lambda row: None)
        life.start()
        self.addCleanup(life.close)
        life.connect("space", id="t", title="T", address=space.address)
        wait_for(lambda: life.places["t"].online)
        chat = wait_for(lambda: life.chats.find("t"))
        life.levels[chat] = "owner"
        refused = life.act(chat, "test.pack", "box:1", {"balls": ["ball:2", "ball:nowhere"]})
        self.assertEqual(refused["reason"], {"code": "test.no_such_thing", "text": "there is no ball:nowhere"})
        life.levels[chat] = "own"   # on its own, in a place that lets it only watch
        self.assertEqual(life.act(chat, "test.toggle", "lamp:1", {})["reason"]["code"], "forbidden")
        life.pause()
        self.assertEqual(life.act(chat, "test.toggle", "lamp:1", {})["reason"],
                         {"code": "harness.paused", "text": "the identity is paused"})

    def test_a_recorded_outcome_keeps_the_chats_numbering_and_shows_its_reason_as_a_line(self):
        from harness_agent.places.chats import Chats, outcome_fields
        from harness_agent.memory.state import Identity

        chats = Chats(Identity("default"))
        chats.ensure("c", kind="new", title="c")
        first = chats.record("c", "user", text="send it")
        outcome = {"id": "a.1", "end": "refused", "seq": 999, "reason": {"code": "constraint", "text": "too many",
                                                                        "data": {"constraint": "test.capacity"}}}
        row = chats.record("c", "outcome", verb="test.pack", **outcome_fields(outcome))
        self.assertEqual(row["seq"], first["seq"] + 1)
        self.assertEqual((row["end"], row["reason"]), ("refused", "too many"))
        self.assertEqual(row["outcome"], outcome)

    def test_an_approval_the_channel_did_not_take_is_recorded_in_the_main_conversation(self):
        from types import SimpleNamespace

        from harness_agent.safety.approvals import Approvals
        from harness_agent.places.chats import MAIN, Chats
        from harness_agent.memory.state import Identity

        unknown = {"id": "a.1", "end": "unknown", "unconfirmed": ["delivered", "finished"],
                   "reason": {"code": "harness.no_outcome", "text": "no outcome within 90 s; the action may still "
                                                                    "finish (its ID is a.1)"}}
        sent = []
        channel = SimpleNamespace(id="qq", row={"owner": "555"}, online=True,
                                  act=lambda verb, args, obj: sent.append((verb, obj)) or unknown)
        life = SimpleNamespace(places={"qq": channel}, chats=Chats(Identity("default")),
                               channel_kinds={"qq": {"messages": {"send": "qq.send"}}})
        Approvals._to_channel(SimpleNamespace(life=life), "A1 — send? Reply \"A1 approve\"")
        self.assertEqual(sent, [("qq.send", "private:555")])
        row = [r for r in life.chats.read(MAIN) if r["event"] == "outcome"][-1]
        self.assertEqual((row["verb"], row["channel"], row["end"]), ("qq.send", "qq", "unknown"))
        self.assertIn("may still finish", row["reason"])


def test_space_process(listen, data):
    """The SDK's test space in a process of its own (`python -m agent_space.testing test-space`):
    its tree, whose terminate() returns when all of it is gone, and its address. sys.executable
    may be a virtual environment's launcher: killing and waiting for that alone leaves the
    interpreter behind it with the record still open."""
    child = subprocess.Popen([sys.executable, "-m", "agent_space.testing", "test-space", "--listen", listen,
                              "--data", data], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             start_new_session=os.name != "nt")
    tree = ProcessTree(child)
    address = child.stdout.readline().decode().strip()
    child.stdout.close()
    return child, tree, address


class TheSpaceCrashes(unittest.TestCase):
    def test_an_action_under_way_when_the_space_crashes_and_restarts_may_have_been_done(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        _, tree, address = test_space_process("ws://127.0.0.1:0", folder.name)
        self.addCleanup(lambda: tree.terminate())
        told = Told()
        place = entered(self, SpacePlace({"id": "t", "kind": "space", "address": address}, told,
                                         key=generate_key(), act_timeout=20, retry=0.1), told)
        under_way = []
        thread = threading.Thread(target=lambda: under_way.append(place.act("test.wait", {"seconds": 30})))
        thread.start()
        time.sleep(0.5)
        tree.terminate()
        _, tree, _ = test_space_process(f"ws://127.0.0.1:{urlparse(address).port}", folder.name)
        thread.join(15)
        self.assertEqual(under_way[0]["end"], "unknown")
        self.assertEqual(under_way[0]["reason"]["code"], "restarted")
        self.assertIn("may have been done", under_way[0]["reason"]["text"])
        wait_for(lambda: place.online)
        self.assertEqual(place.act("test.toggle", None, "lamp:1")["end"], "done")


class ServedSpace(SpacePlace):
    """A place whose space a process of its own serves: here the SDK's test space."""

    def _serve(self):
        self.child, self._child_tree, address = test_space_process("ws://127.0.0.1:0", self.row["data"])
        self.child.stdout = None   # closed once read
        return address


class ItsProcessEnds(unittest.TestCase):
    def test_the_process_is_started_again_after_a_wait_and_the_place_entered_again(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        told = Told()
        place = entered(self, ServedSpace({"id": "s", "kind": "space", "serve": ["test"], "data": folder.name},
                                          told, key=generate_key(), act_timeout=10, retry=1.0), told)
        self.assertEqual(place.environment.joined["role"], "owner")
        first = place.child
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["result"], {"value": 1})
        ended = time.monotonic()
        first.kill()   # less than `retry` after it was entered: started again after that wait
        wait_for(lambda: [e for e in told.of("place.offline")
                          if e["data"]["reason"].startswith("the process serving the space ended")])
        wait_for(lambda: place.child is not first)
        self.assertGreaterEqual(time.monotonic() - ended, 1.0)
        wait_for(lambda: place.online)
        self.assertEqual(place.act("test.add", {"n": 1}, "counter:1")["result"], {"value": 2})
        second = place.child
        place.close()
        wait_for(lambda: second.poll() is not None)


if __name__ == "__main__":
    unittest.main()
