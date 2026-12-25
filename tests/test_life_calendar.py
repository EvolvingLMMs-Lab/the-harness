"""The calendar of an agent is the one in its world: what the person at a frontend, another agent and the Agent itself do with it, the
event the behaviour tree gets when an entry comes due, what the frontends show, and the entries that earlier versions kept in
a file. A real `Life` on an identity of its own each time, and a real `Service` for what comes in by the routes."""

from __future__ import annotations

import contextlib
import io
import json
import re
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import LifeWorldCase, _Model, until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_calendar import CALENDAR
from harness_agent.runtime.world_exchange import USER
from world_entries import add, change, remove

AGENT = {"object": "/Agent"}
DAY = 86400
ROOT = Path(__file__).resolve().parents[1]


def iso(at):
    return datetime.fromtimestamp(at).isoformat(timespec="minutes")


class RouteTests(ExchangeCase):
    def ask(self, **body):
        return json.loads(json.dumps(host.api["calendar"](self.server, {"identity": "ada", **body})))

    def shown(self, answer, entry):
        return [row for row in answer["entries"] if row["id"] == entry]

    def old_files(self):
        return [file.name for file in self.ada.identity.directory.glob("calendar*.json*") if file.name not in ("calendar-state.json", "calendar-log.jsonl")]

    def test_what_the_person_does_is_done_in_the_world(self):
        start = (int(time.time()) // 60 + 100) * 60
        stretch = {"from": iso(start - 3 * DAY), "to": iso(start + 3 * DAY)}
        answer = self.ask(action="add", title="call Lin", note="about the talk", at=iso(start), until=iso(start + 1800), kind="reminder", **stretch)
        made = answer["result"]
        path = made["id"]
        self.assertEqual(path, f"{CALENDAR}/1")
        entry = self.content(self.ada, path)
        self.assertEqual({name: entry[name] for name in ("text", "time", "lasts", "kind", "repeat", "creator")},
                         {"text": "call Lin\nabout the talk", "time": start, "lasts": 1800, "kind": "reminder", "repeat": None,
                          "creator": on_host(USER)})
        self.assertEqual({name: made[name] for name in ("title", "note", "at", "until", "kind", "repeat", "by", "chat", "done")},
                         {"title": "call Lin", "note": "about the talk", "at": start, "until": start + 1800, "kind": "reminder",
                          "repeat": None, "by": "owner", "chat": MAIN, "done": None})
        self.assertLessEqual({"start", "end", "entries", "paused_own", "paused", "result"}, set(answer))
        self.assertEqual(self.shown(answer, path), [{
            "id": path, "title": "call Lin", "start": start, "end": start + 1800, "has_end": True, "repeat": None, "note": "about the talk",
            "kind": "reminder", "by": "owner", "who": "owner", "chat": MAIN, "planned": True, "missed": False, "outcome": None}])

        answer = self.ask(action="update", id=path, title="call Lin and Bo", repeat="daily", until=None, **stretch)
        self.assertEqual((answer["result"]["title"], answer["result"]["note"], answer["result"]["until"]), ("call Lin and Bo", "about the talk", None))
        self.assertGreater(len(self.shown(answer, path)), 1)
        entry = self.content(self.ada, path)
        self.assertEqual((entry["text"], entry["repeat"], entry["time"], "lasts" in entry), ("call Lin and Bo\nabout the talk", "daily", start, False))
        moved = self.ask(action="move", id="1", at=iso(start + 3600), until=iso(start + 7200))["result"]  # the last step of the path will do
        self.assertEqual((moved["at"], moved["until"]), (start + 3600, start + 7200))
        self.assertEqual(self.content(self.ada, path)["time"], start + 3600)
        self.assertEqual([row["id"] for row in self.ask(q="LIN AND")["entries"]], [path])

        self.assertEqual(self.ask(action="remove", id=path)["result"]["title"], "call Lin and Bo")
        self.assertEqual(self.names(self.ada, CALENDAR), [])
        back = self.ask(action="restore")["result"]
        self.assertEqual((back["id"], back["title"], back["at"], back["until"], back["repeat"], back["kind"]),
                         (f"{CALENDAR}/2", "call Lin and Bo", start + 3600, start + 7200, "daily", "reminder"))
        self.assertEqual(self.content(self.ada, back["id"])["creator"], on_host(USER))
        with self.assertRaises(Problem) as nothing:  # it is back already
            self.ask(action="restore")
        self.assertEqual(nothing.exception.code, "calendar_gone")
        with self.assertRaises(Problem):
            self.ask(action="restore", id=path)
        self.assertEqual(self.names(self.ada, CALENDAR), ["2"])
        self.assertEqual(self.old_files(), [])

    def test_removed_ones_are_put_back_the_last_first(self):
        soon = time.time() + 9000
        one, two = (self.ask(action="add", title=title, at=soon)["result"]["id"] for title in ("one", "two"))
        self.ask(action="remove", id=one)
        self.ask(action="remove", id=two)
        self.assertEqual([self.ask(action="restore")["result"]["title"] for _ in range(2)], ["two", "one"])
        first = self.names(self.ada, CALENDAR)
        self.ask(action="remove", id=first[0])
        self.ask(action="remove", id=first[1])
        self.assertEqual(self.ask(action="restore", id=first[0])["result"]["title"], "two")

    def test_what_is_not_right_changes_nothing(self):
        soon = time.time() + 9000
        path = self.ask(action="add", title="tea", at=soon)["result"]["id"]
        before = self.content(self.ada, path)
        for body, code in (({"action": "add", "title": " ", "at": soon}, "calendar_title"), ({"action": "add", "title": "x", "at": "soon"}, "calendar_time"),
                           ({"action": "add", "title": "x"}, "calendar_time"), ({"action": "add", "title": "x", "at": soon, "kind": "party"}, "calendar_kind"),
                           ({"action": "update", "id": path, "title": "half", "until": soon - 9}, "calendar_time"),
                           ({"action": "update", "id": path, "repeat": "hourly"}, "calendar_repeat"), ({"action": "poke"}, "no_action")):
            with self.subTest(body), self.assertRaises(Problem) as refused:
                self.ask(**body)
            self.assertEqual(refused.exception.code, code)
        for action in ("update", "remove"):
            with self.assertRaisesRegex(ValueError, "no calendar entry"):
                self.ask(action=action, id=f"{CALENDAR}/9", title="x")
        self.assertEqual((self.names(self.ada, CALENDAR), self.content(self.ada, path)), (["1"], before))

    def test_a_time_that_has_passed_is_missed_and_wakes_nothing(self):
        judged = heard(self.ada)
        past = time.time() - 3600
        made = self.ask(action="add", title="was yesterday", at=past - DAY)["result"]
        self.assertTrue(made["missed"])
        moved = self.ask(action="add", title="was tomorrow", at=past + 2 * DAY)["result"]
        self.assertNotIn("missed", moved)
        self.assertTrue(self.ask(action="update", id=moved["id"], at=past)["result"]["missed"])
        self.assertTrue(until(lambda: all(self.content(self.ada, one["id"])["state"] == "due" for one in (made, moved))))
        self.settled(self.ada)
        self.assertEqual(judged, [])
        shown = self.ask(**{"from": iso(past - 2 * DAY), "to": iso(past + DAY)})
        self.assertEqual([self.shown(shown, one["id"])[0]["outcome"] for one in (made, moved)], ["missed", "missed"])
        self.assertNotIn("missed", self.ask(action="update", id=made["id"], at=past + 2 * DAY)["result"])

    def test_the_same_programs_whoever_it_is_from(self):
        soon = time.time() + 9000

        def programs(account):
            last = self.ada._last_execution()
            for kind, content, entry in (("create", {"text": "tea", "time": soon}, None), ("change", {"text": "coffee"}, True), ("remove", None, True)):
                path = entry and f"{CALENDAR}/{self.names(self.ada, CALENDAR)[-1]}"
                self.assertTrue(self.service.exchange.event(account, "ada", "calendar", kind, content=content, object=path).entered)
                if kind == "create":
                    path = f"{CALENDAR}/{self.names(self.ada, CALENDAR)[-1]}"
                    self.assertEqual(self.content(self.ada, path)["creator"], on_host(account))
                    name = path
            return [(one.path.replace(name, "ENTRY"), one.program, [(change.how, change.path.replace(name, "ENTRY")) for change in one.changed])
                    for one in self.records(self.ada, after=last)]

        by_person = programs(USER)
        self.assertGreater(len(by_person), 9)
        self.assertEqual(by_person, programs("bo"))

    def test_an_entry_of_another_agent_comes_due(self):
        judged = heard(self.ada)
        soon = time.time() + 1
        self.service.exchange.event("bo", "ada", "calendar", "create", content={"text": "meet", "time": soon})
        self.assertTrue(until(lambda: judged))
        self.assertEqual((judged[0]["by"], judged[0]["data"]["by"], judged[0]["data"]["due_at"]), ("harness:bo", "harness:bo", soon))
        row, = [row for row in self.ask()["entries"] if row.get("planned")]
        self.assertEqual((row["by"], row["who"]), ("harness:bo", "harness:bo"))

    def test_showing_the_entries_executes_nothing(self):
        for number in range(3):
            self.ask(action="add", title=f"entry {number}", at=time.time() + 9000 + number, repeat="daily")
        self.settled(self.ada)
        self.ada.activity.log(kind="turn", who="own", title="tidied up", start=time.time() - 60, end=time.time())
        still, last = self.disk(self.ada), self.ada._last_execution()
        self.ada.calendar.world_changed()  # read anew
        entries = self.ask()["entries"] + self.ask(q="entry")["entries"]
        self.ada.calendar.slot_snapshot()
        self.assertTrue({"entry 0", "tidied up"} <= {row["title"] for row in entries})
        self.assertEqual((self.disk(self.ada), self.ada._last_execution()), (still, last))

    def test_what_the_agent_planned_and_the_person_changed_is_remembered(self):
        entry = self.call(self.ada, CALENDAR, "create", text="practise the form", time=time.time() + 9000)
        key = "calendar: practise the form"
        self.ask(action="update", id=entry, at=time.time() + 90000)
        self.assertIn("My owner moved", self.ada.identity.memory()["entries"][key]["text"])
        self.ask(action="remove", id=entry)
        self.assertIn("My owner removed", self.ada.identity.memory()["entries"][key]["text"])
        self.ask(action="restore")
        self.assertNotIn(key, self.ada.identity.memory()["entries"])


def heard(life):
    """The events `calendar.due` that the tree of a life is asked about from now on."""
    events, judge = [], life.tree.judge

    def judged(view):
        if (event := view.get("event")) and event.get("kind") == "calendar.due":
            events.append(event)
        return judge(view)

    life.tree.judge = judged
    return events


class ToolTests(LifeWorldCase):
    def test_the_agent_schedules_by_a_call(self):
        life = self.life()
        entry = self.call(life, CALENDAR, "create", text="tidy the links", time="2030-03-04T15:00", lasts=1800)
        own = self.content(life, entry)
        self.assertEqual((own["creator"], own["time"], own["lasts"]), (AGENT, datetime(2030, 3, 4, 15).timestamp(), 1800))
        created = self.records(life, program="create")[-1]
        self.assertEqual((created.caller, created.cause.path), (life.world.resolve("/Agent"), "/Agent"))
        shown = life.calendar.find(entry)
        self.assertEqual((shown["by"], shown["kind"]), ("agent", "plan"))
        self.call(life, CALENDAR, "change", entry=entry, text="tidy all links")
        self.call(life, CALENDAR, "remove", entry=entry)
        said = [(row["action"], row["entry"]["title"]) for row in life.chats.read(MAIN) if row["event"] == "calendar"]
        self.assertEqual(said, [("added", "tidy the links"), ("changed", "tidy all links"), ("removed", "tidy all links")])

    def test_a_turn_of_its_own_does_not_change_what_the_owner_scheduled(self):
        life = self.life()
        entry = add(life, "pay rent", time.time() + 9000)["id"]
        for level in ("own", "owner"):
            life.levels[MAIN] = level
            for program, given in (("change", {"text": "pay less"}), ("remove", {})):
                for path in (entry, entry.rpartition("/")[2]):
                    if level == "own":
                        self.assertIn("only your owner", self.refused(life, "call", path=CALENDAR, program=program, arguments={"entry": path} | given))
            if level == "owner":
                self.call(life, CALENDAR, "change", entry=entry, text="pay rent today")
        self.assertEqual(self.content(life, entry)["text"], "pay rent today")

    def test_nothing_is_left_of_the_calendar_tool(self):
        life = self.life()
        session = life._session(MAIN)
        self.assertNotIn("calendar", session._life_tools())
        self.assertNotIn("calendar", life._registered_life_tools_for(MAIN))
        self.assertNotIn("calendar", life._loop_wake_clocks(life.clock()))
        shown = life._resolve_context_provider("calendar", MAIN, native_agent=True)
        self.assertIn(CALENDAR, shown)
        self.assertIn("life__world(", shown)
        found = []
        for file in (ROOT / "packages" / "agent" / "harness_agent").rglob("*.py"):
            text = file.read_text(encoding="utf-8")
            found += [(file.name, one) for one in re.findall(r"life__calendar|life\.calendar\(|peek_due|mark_due|_calendar_action|_next_calendar_due|places\.calendar", text)]
        self.assertEqual(found, [])

    def test_the_blackboard_says_what_the_calendar_has(self):
        base = datetime(2026, 12, 1, 10).timestamp()
        life = Life(Identity("ada"), model=lambda *a, **k: _Model(), clock=lambda: base, orient_on_start=False)
        self.lives.append(life)
        life.start()
        entry = add(life, "focus", base + 2700, until=base + 4500, by="agent")["id"]
        self.assertEqual(life.calendar.slot_snapshot(base)["free_slot_minutes"], 45)
        self.assertTrue(life.calendar.slot_snapshot(base + 3000)["calendar_active_block"])
        self.assertFalse(life.calendar.slot_snapshot(base + 4500)["calendar_active_block"])
        remove(life, entry)
        self.assertEqual(life.calendar.slot_snapshot(base)["upcoming_blocks_today"], 0)


class DueCase(LifeWorldCase):
    def setUp(self):
        super().setUp()
        self.now = datetime(2026, 12, 1, 8).timestamp()

    def life(self, name="ada"):
        life = Life(Identity(name), model=lambda *a, **k: _Model(), clock=lambda: self.now, orient_on_start=False)
        self.lives.append(life)
        life.start()
        life.heard, life.items, item = heard(life), 0, life._loop_item

        def done(one):
            item(one)
            life.items += 1

        life._loop_item = done
        life.woken = []
        wake = life.wake
        life.answered = []  # the chat and the node, for each event that a node took
        answer = life._answer
        life._answer = lambda chat, taken, event=None, **more: (
            life.answered.append((chat, taken["node"])) if (event or {}).get("kind") == "calendar.due" else None, answer(chat, taken, event, **more))[1]
        life.wake = lambda chat, why, **more: (life.woken.append((chat, why, more)) if more.get("entry") else None, wake(chat, why, **more))[1]
        return life

    def settled(self, life):
        """The loop has nothing to do, and no turn goes on, for a while: a turn can be followed by another."""
        quiet = 0
        for _ in range(400):
            quiet = quiet + 1 if life.inbox.empty() and not life.busy and not life._settling and not life._pending_turn_settled else 0
            if quiet == 6:
                return
            time.sleep(0.05)
        self.fail("it does not settle")

    def at(self, life, moment):
        """The clock shows this time, and the loop is there for it."""
        self.now, before = moment, life.items
        life.inbox.put(("tick",))
        self.assertTrue(until(lambda: life.items > before))
        self.settled(life)


class DueTests(DueCase):
    def test_the_tree_gets_the_event_it_had(self):
        for by, kind, node, whose in (("owner", "task", "owner_calendar_due", "owner"), ("agent", "plan", "agent_calendar_due", "own")):
            with self.subTest(by):
                life = self.life(by)
                due = self.now + 60
                entry = add(life, "stand-up notes\nwith Lin", due, by=by)["id"]
                self.at(life, due - 1)
                self.assertEqual((life.heard, life.woken), ([], []))
                self.at(life, due + 2)
                self.assertEqual(life.heard, [{"kind": "calendar.due", "scope": "internal", "by": by, "time": due + 2,
                                               "data": {"id": entry, "due_at": due, "by": by, "kind": kind, "title": "stand-up notes"}}])
                (chat, why, more), = life.woken
                self.assertEqual((chat, why, more["whose"], more["entry"], life.answered),
                                 (MAIN, "on the calendar: stand-up notes", whose, entry, [(MAIN, node)]))
                self.assertTrue(until(lambda: any(row["event"] == "woken" for row in life.chats.read(MAIN)) and not life.busy))
                own = self.content(life, entry)
                self.assertEqual((own["state"], own["due"]), ("due", due))
                self.assertTrue(until(lambda: "completed_at" in self.row(life, entry)))
                self.at(life, due + 600)
                self.assertEqual((len(life.heard), len(life.woken)), (1, 1))

    def row(self, life, entry):
        return next(row for row in life.calendar.week()["entries"] if row["id"] == entry)

    def test_the_loop_sleeps_until_then(self):
        offset = self.now - time.time()
        life = Life(Identity("ada"), model=lambda *a, **k: _Model(), clock=lambda: time.time() + offset, orient_on_start=False)
        self.lives.append(life)
        looks = []
        look = life._loop_look
        life._loop_look = lambda: (looks.append(life.clock()), look())[1]
        life.start()
        judged = heard(life)
        self.settled(life)
        due = life.clock() + 3
        add(life, "tea", due, by="agent")
        self.settled(life)
        before = len(looks)
        self.assertAlmostEqual(life._loop_planned_wake, due, delta=0.001)
        self.assertTrue(until(lambda: judged, 10))
        self.assertLess(judged[0]["time"] - due, 1.0)
        self.assertEqual([one for one in looks[before:] if one < due - 0.1], [])
        self.assertEqual((life.loop_idle_wakeups, judged[0]["data"]["due_at"]), (0, due))

    def test_one_that_repeats_is_heard_each_time_once(self):
        life = self.life()
        due = self.now + 60
        entry = add(life, "report", due, repeat="daily", by="owner")["id"]
        for number in range(3):
            self.at(life, due + number * DAY + 1)
            self.at(life, due + number * DAY + 3600)
            self.assertEqual([event["data"]["due_at"] for event in life.heard], [due + n * DAY for n in range(number + 1)])
        self.assertEqual(len(life.woken), 3)
        self.at(life, due + 6 * DAY + 1)  # the computer was off for some: once, for the last
        self.assertEqual([event["data"]["due_at"] for event in life.heard][3:], [due + 6 * DAY])
        outcomes = [row["outcome"] for row in life.calendar.week(due, due + 4 * DAY)["entries"] if row["id"] == entry]
        self.assertEqual(outcomes[:3], ["hello back"] * 3)
        self.assertIsNone(outcomes[3])

    def test_after_a_restart(self):
        life = self.life()
        due = self.now + 60
        add(life, "once", due, by="agent")
        add(life, "daily", due + 60, repeat="daily")
        life.close()
        self.now = due + 5
        life = self.life()
        life.inbox.put(("tick",))
        self.assertTrue(until(lambda: life.calendar.find("1")["done"]))
        self.at(life, due + 61)
        self.assertEqual([(more["entry"], chat) for chat, _, more in life.woken][-1:], [(f"{CALENDAR}/2", MAIN)])
        whys = [why for row in life.chats.read(MAIN) if row["event"] == "woken" for why in row["why"]]
        self.assertTrue(until(lambda: not life.busy))
        self.assertEqual(sorted(why for why in whys if "calendar" in why), ["on the calendar: daily", "on the calendar: once"])
        self.at(life, due + 60 + DAY)
        self.assertEqual(life.heard[-1]["data"], {"id": f"{CALENDAR}/2", "due_at": due + 60 + DAY, "by": "owner", "kind": "task", "title": "daily"})

    def test_what_the_tree_does_not_take_waits_for_it(self):
        life = self.life()
        due = self.now + 60
        agents, owners, gone = (add(life, text, due, by=by)["id"] for text, by in (("mine", "agent"), ("yours", "owner"), ("gone", "agent")))
        life.pause()
        self.at(life, due + 1)
        self.assertEqual(self.content(life, owners)["state"], "due")
        self.assertEqual(life.heard, [])
        life.close()
        Identity("ada").set_setting("proactive", "off")
        life = self.life()  # still paused
        remove(life, gone)
        self.settled(life)
        self.assertEqual(life.heard, [])
        life.resume()
        self.assertTrue(until(lambda: life.woken))
        self.assertEqual([more["entry"] for _, _, more in life.woken], [owners])
        self.assertIsNone(next(row for row in life.calendar.week()["entries"] if row["id"] == agents)["outcome"])
        Identity("ada").set_setting("proactive", "on")
        self.at(life, due + 60)
        self.assertEqual([more["entry"] for _, _, more in life.woken], [owners, agents])
        self.assertNotIn(gone, [event["data"]["id"] for event in life.heard])

    def test_the_chat_it_was_asked_for_in_is_woken(self):
        life = self.life()
        project = mock.Mock(row={"id": "proj", "title": "Project"}, kind="folder")
        life.places["proj"] = project
        self.addCleanup(life.places.pop, "proj", None)
        life.chats.ensure("place-proj", kind="place", title="Project", place="proj")
        answer = life.world_action("place-proj", {"op": "call", "path": CALENDAR, "program": "create", "arguments": {"text": "review", "time": self.now + 60}})
        self.assertEqual(life.calendar.find(answer["result"])["chat"], "place-proj")
        self.at(life, self.now + 61)
        self.assertEqual(life.answered, [("place-proj", "agent_calendar_due")])
        self.assertEqual(life.heard[0]["place"], "proj")

    def test_moved_by_the_agent_into_the_past_it_wakes_nothing(self):
        life = self.life()
        entry = add(life, "late", self.now + 9000, by="agent")["id"]
        change(life, entry, by="agent", time=self.now - 60)
        self.at(life, self.now + 1)
        self.assertEqual(life.heard, [])
        self.assertTrue(life.calendar.find(entry)["missed"])
        change(life, entry, by="agent", text="only another text")
        change(life, entry, by="agent", time=self.now + 60)
        self.at(life, self.now + 61)
        self.assertEqual(len(life.heard), 1)


class BroughtOverTests(DueCase):
    def old(self):
        """The calendar of an identity as earlier versions kept it."""
        directory = Identity("ada").directory
        now = self.now
        more = {"until": None, "place": None, "note": "", "created": now - 9 * DAY, "done": None, "chat": MAIN, "repeat": None}
        entries = [more | {"id": "c1", "title": "call Lin", "at": now + 3600, "until": now + 5400, "kind": "reminder", "by": "owner", "note": "bring the notes"},
                   more | {"id": "c2", "title": "tidy up", "at": now + 7200, "kind": "plan", "by": "agent", "chat": "old-chat"},
                   more | {"id": "c3", "title": "report", "at": now - 3 * DAY - 60, "kind": "task", "by": "owner", "repeat": "daily",
                           "done": now - 50, "done_through": now - 60, "outcome": "sent", "completed_at": now - 40},
                   more | {"id": "c4", "title": "is over", "at": now - DAY, "kind": "task", "by": "owner", "done": now - DAY + 5}]
        (directory / "calendar.json").write_text(json.dumps(entries), encoding="utf-8")
        (directory / "calendar-log.jsonl").write_text(json.dumps({"time": now - 600, "kind": "turn", "who": "own", "title": "did it"}) + "\n", encoding="utf-8")
        return directory

    def entries(self, life):
        return [(own["text"], own["time"], own["repeat"], own.get("lasts"), own["kind"], own["creator"])
                for own in (self.content(life, f"{CALENDAR}/{name}") for name in self.names(life, CALENDAR))]

    def test_once(self):
        directory, now = self.old(), self.now
        text = (directory / "calendar.json").read_text(encoding="utf-8")
        life = self.life()
        following = datetime.fromtimestamp(now - 60) + timedelta(days=1)
        expected = [("call Lin\nbring the notes", now + 3600, None, 1800, "reminder", on_host(USER)),
                    ("tidy up", now + 7200, None, None, "plan", AGENT),
                    ("report", following.timestamp(), "daily", None, "task", on_host(USER))]
        self.assertEqual(self.entries(life), expected)
        self.assertFalse((directory / "calendar.json").exists())
        self.assertEqual((directory / "calendar.json.moved").read_text(encoding="utf-8"), text)
        self.assertEqual(json.loads((directory / "calendar-moved.json").read_text(encoding="utf-8")),
                         {"done": True, "entries": {"c1": f"{CALENDAR}/1", "c2": f"{CALENDAR}/2", "c3": f"{CALENDAR}/3", "c4": None}})
        self.assertIn("did it", [row["title"] for row in life.calendar.week()["entries"]])
        self.at(life, now + 1)
        self.assertEqual(life.heard, [])
        life.close()
        (directory / "calendar.json").write_text(text, encoding="utf-8")  # an earlier version was used again
        life = self.life()
        self.assertEqual(self.entries(life), expected)
        self.at(life, following.timestamp())
        self.assertEqual([event["data"]["title"] for event in life.heard][-1], "report")

    def test_cut_short(self):
        self.old()
        real, calls = Life._world_event, []

        def cut(life, value):
            calls.append(value)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(life, value)

        with mock.patch.object(Life, "_world_event", cut), self.assertRaises(KeyboardInterrupt):
            self.life()
        self.lives[-1].close()
        life = self.life()
        self.assertEqual([text for text, *_ in self.entries(life)], ["call Lin\nbring the notes", "tidy up", "report"])

    def test_a_file_that_cannot_be_read_stays(self):
        file = self.old() / "calendar.json"
        file.write_text("[{", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            life = self.life()
        self.assertIn("calendar.json cannot be read", said.getvalue())
        self.assertEqual((self.names(life, CALENDAR), file.read_text(encoding="utf-8")), ([], "[{"))

    def test_from_a_world_that_was_put_aside(self):
        life = self.life()
        add(life, "yours", self.now + 9000, repeat="weekly")
        add(life, "mine", self.now + 9000, by="agent", until=self.now + 9600)
        add(life, "over", self.now + 60)
        life.close()
        (life.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
        self.now += 600
        with contextlib.redirect_stdout(io.StringIO()):
            life = self.life()
        self.assertEqual([(row["title"], row["by"], row["repeat"], row["until"]) for row in life.calendar.rows()],
                         [("yours", "owner", "weekly", None), ("mine", "agent", None, self.now - 600 + 9600)])


if __name__ == "__main__":
    unittest.main()
