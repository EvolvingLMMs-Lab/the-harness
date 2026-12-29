"""The tasks in the world of an agent, as the person at a frontend and another agent create and claim them, and as the frontends show
them. A real `Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import contextlib
import io
import json
import time
import unittest
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import until

from earlier_worlds import WITH_GROWN, lay
from harness_agent import host
from harness_agent.app.tasks import defaults
from harness_agent.memory.state import Identity
from harness_agent.runtime import life_tasks
from harness_agent.runtime.life_tasks import TASKS
from harness_agent.runtime.unopened_world import UnopenedWorld
from harness_agent.runtime.who import USER
from world_entries import not_by_the_agent


class TasksTests(ExchangeCase):
    def shown(self):
        return json.loads(json.dumps(host.api["tasks"](self.server, {"identity": ["ada"]})))["tasks"]

    def of(self, path):
        return next(row for row in self.shown() if row["id"] == path)

    def last(self):
        return f"{TASKS}/{self.names(self.ada, TASKS)[-1]}"

    def test_the_person_creates_and_claims_a_task(self):
        self.assertEqual(self.post(component="tasks", kind="create", content={"text": "water the plants"}),
                         {"identity": "ada", "entered": True, "reason": None})
        path = self.last()
        self.assertEqual((self.content(self.ada, path)["text"], self.content(self.ada, path)["by"]), ("water the plants", on_host(USER)))
        self.assertEqual({name: self.shown()[0][name] for name in ("id", "text", "state", "by", "claimed_by", "claimable")},
                         {"id": path, "text": "water the plants", "state": "open", "by": "owner", "claimed_by": None, "claimable": True})
        mine = self.call(self.ada, TASKS, "create", text="find a poem")
        self.assertEqual((self.of(mine)["by"], self.of(mine)["claimable"]), ("agent", True))
        self.assertTrue(self.post(component="tasks", kind="claim", object=mine)["entered"])
        self.assertEqual(self.content(self.ada, mine)["claim"]["participant"], on_host(USER))
        self.assertEqual({name: self.of(mine)[name] for name in ("state", "claimed_by", "claimable")},
                         {"state": "claimed", "claimed_by": "owner", "claimable": False})
        again = self.post(component="tasks", kind="claim", object=mine)
        self.assertFalse(again["entered"])
        self.assertIn("claimed", again["reason"])

    def test_the_same_programs_whoever_it_is_from(self):
        def programs(account):
            before = self.ada._last_execution()
            path = self.call(self.ada, TASKS, "create", text="find a poem")
            self.settled(self.ada)
            last = self.ada._last_execution()
            for kind, value in (("create", {"content": {"text": "look at this"}}), ("claim", {"object": path})):
                self.assertTrue(self.service.exchange.event(account, "ada", "tasks", kind, **value).entered)
            self.settled(self.ada)
            made = self.last()
            self.assertEqual((self.content(self.ada, made)["by"], self.content(self.ada, path)["claim"]["participant"]), (on_host(account),) * 2)
            self.assertGreater(last, before)
            looks = {one.number for one in self.records(self.ada, after=last) if one.program == "appear"}  # whether the introduction goes on, which has nothing to do with who that is
            return [(one.path.replace(path, "CLAIMED").replace(made, "MADE"), one.program,
                     [(change.how, change.path.replace(path, "CLAIMED").replace(made, "MADE")) for change in one.changed])
                    for one in not_by_the_agent(self.records(self.ada, after=last))
                    if one.path.startswith("/App") and one.number not in looks and getattr(one.cause, "number", None) not in looks]

        by_person = programs(USER)
        self.assertGreater(len(by_person), 5)
        self.assertEqual(by_person, programs("bo"))
        self.assertEqual({row["claimed_by"] for row in self.shown()} & {"owner", "harness:bo"}, {"owner", "harness:bo"})

    def test_every_state_is_shown_as_the_tasks_have_it_and_nothing_is_executed(self):
        now = time.time()
        asked = {name: self.call(self.ada, TASKS, "create", text=name, **more) for name, more in {
            "open": {}, "for bo": {"assigned_to": on_host("bo")}, "by a call": {"done_when": {"object": "/App/chat", "program": "read"}},
            "later": {"appears": now + 9000}, "claimed": {}, "gift": {"attached": {"name": "prize", "content": {}}}}.items()}
        self.service.exchange.event("bo", "ada", "tasks", "claim", object=asked["claimed"])
        self.service.exchange.event("bo", "ada", "tasks", "claim", object=asked["gift"])
        self.service.exchange.event("bo", "ada", "tasks", "create", content={"text": "here", "delivers": asked["gift"]})
        delivered = self.last()
        self.settled(self.ada)
        still, last = self.disk(self.ada), self.ada._last_execution()
        # Meanwhile the loop is not to look at the clock, as it does each second: what others wait for by then would be done.
        with self.ada._world_lock, mock.patch.object(self.ada, "clock", lambda: now + 4 * defaults.DAY), \
                mock.patch.object(self.ada.world, "_clock", lambda: now + 4 * defaults.DAY):
            self.assertEqual((self.of(asked["gift"])["state"], self.of(delivered)["delivers"]), ("completed", asked["gift"]))
            self.assertEqual((self.of(asked["claimed"])["state"], self.of(asked["claimed"])["claimed_by"]), ("open", None))
        shown = {row["text"]: row for row in self.shown()}
        self.assertEqual((self.disk(self.ada), self.ada._last_execution()), (still, last))
        self.assertNotIn("later", shown)
        self.assertEqual([(shown[name]["state"], shown[name]["claimable"]) for name in ("open", "for bo", "by a call", "claimed")],
                         [("open", True), ("open", False), ("open", False), ("claimed", False)])
        self.assertEqual(shown[defaults.COMPONENTS["tasks"][1]]["state"], "completed")  # the Agent has created one
        self.assertEqual({row["by"] for row in self.shown()}, {"app", "agent", "harness:bo"})
        for path in asked.values():
            row = next((row for row in self.shown() if row["id"] == path), None)
            told = self.call(self.ada, TASKS, "read", task=path)
            self.assertEqual(row and row["state"], None if told["state"] == "not appeared" else told["state"])


class NotedTests(ExchangeCase):
    """What is kept of the tasks beside the world."""

    def noted(self):
        self.settled(self.ada)
        return sorted(self.ada.world_tasks._done)

    def test_a_task_is_noted_once_what_was_asked_for_is_done(self):
        before = self.noted()
        with self.assertRaisesRegex(Exception, "the account of this Agent itself"):
            self.call(self.ada, "/App/chat", "send", participant=on_host("ada"), content="hi, me")
        self.assertEqual(self.noted(), before)
        self.settled_message(self.ada, self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content="hi"))
        self.assertTrue(until(lambda: "1" in self.noted()))


class PutAsideTests(ExchangeCase):
    """The world of `ada` cannot be read any more, and another takes its place."""

    def again(self):
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"not a database" * 999)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.ada = self.service.life("ada")
        self.assertIn("cannot be read", said.getvalue())
        self.assertNotIn("tasks are only in", said.getvalue())

    def leads_to(self, link, path):
        """The path, if the link leads to what is at it."""
        return path if self.content(self.ada, link)["link"] == self.ada.world.resolve(path).id else None

    def everything(self):
        """The contents of the tasks, what a reader is told of each, where its links lead and what is waited for."""
        own = self.content(self.ada, TASKS)
        there, coming = sorted(self.names(self.ada, TASKS), key=int), {number: one["task"] for number, one in own["coming"].items()}  # those are no objects yet
        numbers = [*there, *coming]
        kept = {number: {name: value for name, value in self.content(self.ada, f"{TASKS}/{number}").items() if name not in ("programs", "permissions")}
                for number in there} | coming
        for claim in [one["claim"] for one in kept.values() if one["claim"]]:
            claim.pop("after"), claim.pop("done", None)
        told = {}
        for number in numbers:
            told[number] = self.call(self.ada, TASKS, "read", task=f"{TASKS}/{number}")
            if told[number]["done"]:
                told[number]["done"].pop("number", None)
        with self.ada._world_lock:
            links = {number: {name: self.leads_to(f"{TASKS}/{number}/{name}", kept[number][name]) for name in self.names(self.ada, f"{TASKS}/{number}")}
                     for number in there}
        return {"coming": sorted(coming, key=int), "contents": kept, "told": told, "links": links, "waits": sorted(own["waits"], key=str), "tasks": own["tasks"], "began": own["began"],
                "due": own["due"], "appeared": own["introduction"]["appeared"]}

    def test_from_a_world_that_did_not_begin(self):
        """There were no tasks in it yet, so the new one has those that it begins with."""
        self.ada.pause()
        self.again()
        self.assertEqual(self.names(self.ada, TASKS), [])
        self.again()
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.ada.resume()
        self.assertNotIn("tasks are only in", said.getvalue())
        self.assertEqual((self.names(self.ada, TASKS), len(self.content(self.ada, TASKS)["introduction"]["appeared"])), (["1", "2", "3"], 1))

    def test_all_tasks_are_in_the_new_world_as_they_were(self):
        now, me = time.time(), {"object": "/Agent"}
        self.settled(self.ada)
        entry = self.call(self.ada, "/App/calendar", "create", text="tea", time=now - 60) and self.call(
            self.ada, "/App/calendar", "create", text="dinner", time=now + 9000)  # the number of the second is another afterwards
        self.assertTrue(self.service.exchange.event("bo", "ada", "tasks", "create", content={"text": "draw a cat"}, id="1").entered)
        others = self.last()
        self.call(self.ada, TASKS, "claim", task=others)
        linked = self.call(self.ada, TASKS, "create", text="look", target=others)
        dinner = self.call(self.ada, TASKS, "create", text="cook", target=entry)
        prize = self.call(self.ada, TASKS, "create", text="hello", done_when={"object": "/App/chat", "program": "read"},
                          attached={"name": "prize", "content": {}})
        self.call(self.ada, TASKS, "claim", task=prize)
        later = self.call(self.ada, TASKS, "create", text="later", appears=now + 9000, target=others)
        delivery = self.call(self.ada, TASKS, "create", delivers=others, text="a cat")
        self.settled(self.ada)
        before = self.everything()
        states = {row["text"]: (row["state"], row["claimed_by"]) for row in self.shown()}
        texts = {name: one[1] for name, one in defaults.COMPONENTS.items()}
        self.assertEqual((states[texts["calendar"]] if texts["calendar"] in states else None, states[texts["tasks"]], states[texts["chat"]]),
                         (None, ("completed", "agent"), ("claimed", "agent")))
        self.assertEqual((before["coming"], before["told"][later.rpartition("/")[2]]["state"]), ([later.rpartition("/")[2]], "not appeared"))
        self.assertEqual({wait["program"] for wait in before["waits"]}, {"day", "due", "appear"})
        self.assertGreater(min(wait["time"] for wait in before["waits"] if "time" in wait), now)

        for _ in range(2):  # and from that one to the next
            self.again()
            after = self.everything()
            moved = after["contents"][dinner.rpartition("/")[2]]["target"]
            self.assertEqual((self.content(self.ada, moved)["text"], after["links"][dinner.rpartition("/")[2]]), ("dinner", {"target": moved}))
            for found in (before, after):  # the entry has another number, and nothing else is another
                number = dinner.rpartition("/")[2]
                found["contents"][number].pop("target", None), found["told"][number].pop("target", None), found["links"][number].pop("target", None)
            self.assertEqual(after, before)
            self.assertEqual({row["text"]: (row["state"], row["claimed_by"]) for row in self.shown()}, states)
            self.assertEqual(set(self.content(self.ada, TASKS)["introduction"]["done"]), {"calendar", "tasks"})  # the group of the calendar is still to come, though that is done
        self.assertEqual(after["links"][linked.rpartition("/")[2]], {"target": others})
        self.assertEqual(self.content(self.ada, others)["claim"]["participant"], me)

        # They go on from there: what is awaited is, and what is repeated is known.
        self.assertTrue(self.service.exchange.event("bo", "ada", "tasks", "create", content={"text": "draw a cat"}, id="1").entered)
        self.assertEqual(self.last(), delivery)
        self.assertTrue(self.service.exchange.event("bo", "ada", "tasks", "claim", object=delivery).entered)
        self.assertEqual(self.of(others)["state"], "completed")
        self.assertEqual(self.of(prize)["state"], "claimed")
        self.call(self.ada, "/App/chat", "read", participant=on_host("bo"))
        self.assertEqual(self.of(prize)["state"], "completed")

    def test_the_introduction_goes_on(self):
        """Completed half before and half after, it is completed, and what follows it comes once."""
        self.settled(self.ada)
        call = {"path": TASKS, "program": "create", "number": 1, "time": time.time()}
        completed = dict.fromkeys(("1", "2", "3", "chat", "browser", "tasks", "terminal", "calendar"), call)
        beside = UnopenedWorld.beside
        with (mock.patch.object(UnopenedWorld, "beside", lambda before, name, default: dict(completed) if name == "tasks-done.json" else beside(before, name, default)),
              mock.patch.object(life_tasks, "read", lambda *_, **__: {})):
            self.again()
        states = {row["id"]: row["state"] for row in self.shown()}
        self.assertEqual(states, {f"{TASKS}/{number}": "completed" if number < 6 else "claimed" for number in range(1, 7)})
        work = self.call(self.ada, "/App/showcase", "publish", title="a poem", kind="markdown", body="x")
        self.assertTrue(until(lambda: self.content(self.ada, work)["state"] == "published"))
        self.assertEqual(self.of(f"{TASKS}/8")["state"], "claimed")  # the last group is there now
        self.assertEqual(len(self.names(self.ada, TASKS)), 8)

    def test_from_a_world_of_an_earlier_version(self):
        """There each task was an object from the beginning. Here one is when it appears."""
        lay(identity := Identity("cy"), WITH_GROWN)
        (identity.world_storage / "world.db").write_bytes(b"not a database" * 999)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            cy = self.service.life("cy")
        self.assertIn("cannot be read", said.getvalue())
        self.settled(cy)
        own = self.content(cy, TASKS)
        there = {number: self.content(cy, f"{TASKS}/{number}")["group"] for number in self.names(cy, TASKS)}
        self.assertGreaterEqual(own["tasks"], 8)  # it is the counter of that world
        self.assertEqual(sorted({group for group in there.values() if group}), list(range(1, len(own["introduction"]["appeared"]) + 1)))
        self.assertEqual(sum(group is not None for group in there.values()), 8 if len(own["introduction"]["appeared"]) == 3 else 3 * len(own["introduction"]["appeared"]))

    def test_nobody_else_brings_that_about(self):
        with self.assertLogs("harness_agent.world", "WARNING"):
            self.assertFalse(self.service.exchange.event("bo", "ada", "tasks", "kept", content={"tasks": {}}).entered)

    shown, of, last = TasksTests.shown, TasksTests.of, TasksTests.last


if __name__ == "__main__":
    unittest.main()
