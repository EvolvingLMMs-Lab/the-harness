"""Which participant an object of the App is of (harness_agent.app.participants): the same way for all of them, by what `read` gives and what an
external event is told as."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import COMPONENTS
from harness_agent.app.participants import ONLY
from harness_agent.world import CLOCK_EVENT
from test_world_agent_context import ContextCase
from test_world_agent_tick import ADA, PROBE
from test_world_agent_wake import BOB, call

G = {"platform": "test", "group": "g"}


class ParticipantTests(ContextCase):
    COMPONENTS = (*COMPONENTS, PROBE)

    def by_agent(self, path, program, **arguments):
        """The Agent calls this in a wake. Gives the result."""
        self.clock_event(call(path, program, **arguments), call("/App/probe", "ok", n=1))
        return self.ended[-1].calls[0]["result"]

    def told(self, component, kind, **value):
        """What the Agent is told of an event. Gives also the participant that this is of, None if it is not said."""
        self.enters(component, kind, **value)
        [tick] = list(self.ticks())[-1:]
        happened = tick.arguments["events"][0]["value"]
        return happened["object"], happened.get("participant")

    def of(self, path):
        """The participant of an object, as `read` gives it."""
        return self.w.given_by(path, "read", {ONLY: True})

    def test_it_is_who_made_it_or_else_who_what_contains_it_is_of(self):
        self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        sent = self.by_agent("/App/chat", "send", participant=ADA, content={"text": "hello"})
        self.enters("group_chat", "message", participant=ADA, content={"group": G, "message": {"text": "hi"}})
        in_group = self.by_agent("/App/group_chat", "send", group=G, content={"text": "hello"})
        post, _ = self.told("moments", "post", participant=ADA, content={"id": "1", "post": {"text": "a post"}})
        liked, commented = self.by_agent("/App/moments", "like", post=post), self.by_agent("/App/moments", "comment", post=post, content={"text": "nice"})
        own_post = self.by_agent("/App/moments", "send", content={"text": "mine"})
        work, _ = self.told("showcase", "work", participant=BOB, content={"title": "Rain", "kind": "text", "body": "it rains"})
        entry, _ = self.told("calendar", "create", participant=ADA, content={"text": "tea", "time": self.world_clock.now + 60})
        own_entry = self.by_agent("/App/calendar", "create", text="mine", time=self.world_clock.now + 1e6)
        self.world_clock.now += 61
        self.w.event_occurred(CLOCK_EVENT)
        self.settled()
        feed = self.told("browser", "subscribe", participant=BOB, content={"url": "http://a.test/feed"})[0]
        place = {"place": {"folder": "/home/ada"}, "title": "ada", "system": "Linux", "shell": "/bin/sh", "instructions": None}
        folder, connected_by = self.told("terminal", "connect", participant=ADA, content=place)
        self.assertEqual(connected_by, ADA)  # that is what Ada did, and nothing that goes on there is
        for kind in ("withdraw", "allow"):
            self.assertEqual(self.told("terminal", kind, participant=ADA, content={"program": "execute"}, object=folder), (folder, ADA))
        self.by_agent(folder, "execute", command="make")
        self.assertNotIn("participants", self.content(self.ended[-1].record)["result"])
        self.assertEqual(self.told("terminal", "ended", object=folder, content={"number": 1, "exit_code": 0, "output": ""}), (folder, None))
        self.assertNotIn("participant", self.content(self.ended[-1].record))
        about = [one["record"] for one in self.w.given_by("/Agent/memory", "find", {"participant": ADA, "limit": 100})["records"]]
        self.assertNotIn(self.ended[-1].record, about)
        self.assertNotIn(self.ended[-2].record, about)
        self.assertIn(self.ended[-3].record, about)  # that Ada allowed it
        self.assertIn(self.ended[-5].record, about)  # that Ada connected it
        expected = {"/App/chat/test:ada/1": ADA, sent: ADA, "/App/chat/test:ada": ADA, "/App/group_chat/test:g/1": ADA, in_group: None, "/App/group_chat/test:g": None,
                    post: ADA, liked: ADA, commented: ADA, own_post: None, work: BOB, entry: ADA, f"{entry}/due": ADA, own_entry: None, feed: BOB, folder: None,
                    "/App/chat": None, "/App/terminal": None}
        self.assertEqual({path: self.of(path) for path in expected}, expected)
        for path, of in expected.items():
            if path != "/App/chat":  # it has to be told whose conversation
                found = self.w.given_by(path, "read")
                self.assertIn(found.get("participant"), (of, {"object": "/Agent"}), path)
        # The names there were before stay, and what an object lists is as it was.
        self.assertEqual(self.w.given_by(sent, "read")["sender"], {"object": "/Agent"})
        self.assertEqual(self.w.given_by(work, "read")["work"]["publisher"], BOB)
        self.assertNotIn("participant", self.w.given_by("/App/chat/test:ada", "read")["messages"][0])
        self.assertEqual(self.w.programs(self.w.resolve(sent), parameters=True)["read"], {})

    def test_an_event_is_of_who_did_it_and_else_of_what_it_is_about(self):
        self.enters("chat", "message", participant=ADA, content={"text": "hi"})
        sent = self.by_agent("/App/chat", "send", participant=ADA, content={"text": "hello"})
        self.assertEqual(self.told("chat", "sent", object=sent), (sent, ADA))
        task, of = self.told("tasks", "create", participant=BOB, content={"text": "find a poem"})
        self.assertEqual(of, BOB)
        self.assertEqual(self.told("tasks", "claim", participant=ADA, object=task), (task, ADA))
        in_group = self.told("group_chat", "joined", content={"group": G})
        self.assertEqual(in_group, ("/App/group_chat/test:g", None))
        self.assertEqual(self.told("group_chat", "message", participant=BOB, content={"group": G, "message": {"text": "x"}})[1], BOB)


del ContextCase


if __name__ == "__main__":
    unittest.main()
