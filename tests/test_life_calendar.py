"""The calendar of an agent is the one in its world: what the person at a frontend, another agent and the Agent itself do with it, the
event the behaviour tree gets when an entry comes due, what the frontends show, and the entries that earlier versions kept in
a file. A real `Life` on an identity of its own each time, and a real `Service` for what comes in by the routes."""

from __future__ import annotations

import contextlib
import io
import json
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import LifeWorldCase

from harness.sdk import Problem
from harness_agent import host
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_calendar import CALENDAR, seconds
from harness_agent.runtime.world_exchange import USER
from world_entries import add, not_by_the_agent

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
        self.assertLessEqual({"start", "end", "entries", "paused", "result"}, set(answer))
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

    def test_a_stretch_that_ends_before_it_starts_is_refused(self):
        soon = (int(time.time()) // 60 + 100) * 60
        self.ask(action="add", title="long", at=iso(soon), until=iso(soon + 4 * 3600))
        self.assertEqual(len(self.ask(**{"from": iso(soon + 3600), "to": iso(soon + 3 * 3600)})["entries"]), 1)
        for stretch in ({"from": iso(soon + 3 * 3600), "to": iso(soon + 3600)}, {"from": iso(soon + 2 * DAY), "to": iso(soon + DAY)}):
            with self.subTest(stretch), self.assertRaises(Problem) as refused:
                self.ask(**stretch)
            self.assertEqual(refused.exception.code, "calendar_time")

    def test_a_time_that_is_none_is_named(self):
        soon = time.time() + 9000
        path = self.ask(action="add", title="tea", at=soon)["result"]["id"]
        for body, named in (({"action": "add", "title": "x", "at": iso(soon), "until": "oops"}, "oops"),
                            ({"action": "add", "title": "x", "at": "soon", "until": iso(soon)}, "soon"),
                            ({"action": "update", "id": path, "until": "later"}, "later")):
            with self.subTest(body), self.assertRaises(Problem) as refused:
                self.ask(**body)
            self.assertEqual((refused.exception.code, refused.exception.fix), ("calendar_time", f"not {named!r}"))
        self.assertEqual(self.names(self.ada, CALENDAR), ["1"])

    def test_a_move_is_to_a_time(self):
        soon = time.time() + 9000
        path = self.ask(action="add", title="tea", at=soon)["result"]["id"]
        before = self.content(self.ada, path)
        for body in ({"at": ""}, {"at": " "}, {}, {"until": iso(soon + 60)}):
            with self.subTest(body), self.assertRaises(Problem) as refused:
                self.ask(action="move", id=path, **body)
            self.assertEqual(refused.exception.code, "calendar_time")
        self.assertEqual(self.content(self.ada, path), before)

    def test_seconds_can_be_given_as_text(self):
        soon = (int(time.time()) // 60 + 100) * 60
        made = self.ask(action="add", title="tea", at=str(soon), until=f"{soon + 1800}.0")["result"]  # as a command line gives them
        self.assertEqual((made["at"], made["until"]), (soon, soon + 1800))
        shown = self.ask(**{"from": str(soon - 60), "to": str(soon + 60)})  # and a query
        self.assertEqual((shown["start"], shown["end"], len(self.shown(shown, made["id"]))), (soon - 60, soon + 60, 1))
        self.assertEqual(seconds("20261126", 0), datetime(2026, 11, 26).timestamp())  # an ISO date stays one
        for text in ("-5", "1e9", "nan", "inf", "12 30", ""):
            with self.subTest(text), self.assertRaises(Problem) as refused:
                self.ask(action="add", title="x", at=text)
            self.assertEqual(refused.exception.code, "calendar_time")

    def test_a_time_that_has_passed_is_missed(self):
        past = time.time() - 3600
        made = self.ask(action="add", title="was yesterday", at=past - DAY)["result"]
        self.assertTrue(made["missed"])
        shown = self.ask(**{"from": iso(past - 2 * DAY), "to": iso(past + DAY)})
        self.assertEqual(self.shown(shown, made["id"])[0]["outcome"], "missed")
        self.assertNotIn("missed", self.ask(action="update", id=made["id"], at=past + 2 * DAY)["result"])

    def test_the_same_programs_whoever_it_is_from(self):
        soon = time.time() + 9000

        def programs(account):
            self.settled(self.ada)
            last = self.ada._last_execution()
            for kind, content, entry in (("create", {"text": "tea", "time": soon}, None), ("change", {"text": "coffee"}, True), ("remove", None, True)):
                path = entry and f"{CALENDAR}/{self.names(self.ada, CALENDAR)[-1]}"
                self.assertTrue(self.service.exchange.event(account, "ada", "calendar", kind, content=content, object=path).entered)
                if kind == "create":
                    path = f"{CALENDAR}/{self.names(self.ada, CALENDAR)[-1]}"
                    self.assertEqual(self.content(self.ada, path)["creator"], on_host(account))
                    name = path
            return [(one.path.replace(name, "ENTRY"), one.program, [(change.how, change.path.replace(name, "ENTRY")) for change in one.changed])
                    for one in not_by_the_agent(self.records(self.ada, after=last)) if one.path.startswith("/App")]

        by_person = programs(USER)
        self.assertGreater(len(by_person), 9)
        self.assertEqual(by_person, programs("bo"))

    def test_showing_the_entries_executes_nothing(self):
        for number in range(3):
            self.ask(action="add", title=f"entry {number}", at=time.time() + 9000 + number, repeat="daily")
        self.settled(self.ada)
        self.ada.activity.log(kind="turn", who="own", title="tidied up", start=time.time() - 60, end=time.time())
        still, last = self.disk(self.ada), self.ada._last_execution()
        self.ada.calendar.world_changed()  # read anew
        entries = self.ask()["entries"] + self.ask(q="entry")["entries"]
        self.assertTrue({"entry 0", "tidied up"} <= {row["title"] for row in entries})
        self.assertEqual((self.disk(self.ada), self.ada._last_execution()), (still, last))


class BroughtOverTests(LifeWorldCase):
    def setUp(self):
        super().setUp()
        self.now = 1_790_000_000.0

    def life(self, name="ada"):
        life = self.made(Identity(name), clock=lambda: self.now)
        life.start()
        return life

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
        life.close()
        (directory / "calendar.json").write_text(text, encoding="utf-8")  # an earlier version was used again
        life = self.life()
        self.assertEqual(self.entries(life), expected)

    def test_cut_short(self):
        self.old()
        real, calls = Life._world_event, []

        def cut(life, value, **more):
            calls.append(value)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(life, value, **more)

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
        (life.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        self.now += 600
        with contextlib.redirect_stdout(io.StringIO()):
            life = self.life()
        self.assertEqual([(row["title"], row["by"], row["repeat"], row["until"]) for row in life.calendar.rows()],
                         [("yours", "owner", "weekly", None), ("mine", "agent", None, self.now - 600 + 9600)])


if __name__ == "__main__":
    unittest.main()
