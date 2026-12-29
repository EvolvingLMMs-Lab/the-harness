"""The tasks of the App (harness_agent.app.tasks): what the App suggests at the beginning and each morning after, what
participants ask of each other, how it is delivered and accepted, and reading a few of many tasks."""

from __future__ import annotations

import ast
import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import AGENT, ANYONE, COMPONENTS, NOT_SENT, SENT, Component, create_initial_objects, having, native
from harness_agent.app.browser import NOT_OPENED, OPENED
from harness_agent.app.chat import CHAT, MESSAGE, NAMED
from harness_agent.app.consent import ALLOW
from harness_agent.app.terminal import ENDED, FAILED
from harness_agent.app.tasks import TASKS, defaults, programs
from harness_agent.runtime import life_tasks
from harness_agent.world import CLOCK_EVENT, WorldError
from test_agent_app import OWNER, AppCase
from test_agent_app_chat import comes_twice, gave
from test_world_objects import execute
from test_world_programs import CALL, source

ADA, BOB = {"platform": "mail", "account": "ada"}, {"platform": "mail", "account": "bob"}
ME, OTHER = {"object": "/Agent"}, {"object": "/other"}
APP = REPO / "packages" / "agent" / "harness_agent" / "app"
BEGINNING = datetime(2026, 3, 2, 10)  # of the world, in local time; daylight saving begins within the month in some places
HOUR, DAY = 3600, 86400
TEXTS = {name: [text, *(text for text, _ in days)] for name, (_, text, _, days) in defaults.COMPONENTS.items()}


def component(name):
    """A component with nothing but the programs the tasks look for. Each creates an object, as those of the App do for what is asked of them."""
    _, _, first, days = defaults.COMPONENTS[name]
    names = sorted({*first, *(program for _, own in days for program in own or ()), "other"})
    return Component(name, lambda app: having(**{program: (native(f"{name}.any"), ANYONE) for program in names}), "other",
                     {f"{name}.any": lambda me, arguments: me.create(str(len(me.components()) + 1), {})})


OTHERS = tuple(component(name) for name in defaults.COMPONENTS if name not in ("chat", "tasks"))


class TasksCase(AppCase):
    COMPONENTS = (CHAT, TASKS, *OTHERS)

    def setUp(self):
        super().setUp()
        with self.w._changing():
            self.w._change(self.w.resolve(f"/{AGENT}"), {"programs": {"call": CALL}})
        self.add("other", {"programs": {"call": CALL}})

    def begin(self):
        self.w.begin()
        self.clock(1, 10)

    def clock(self, day, hour=0):
        """The clock shows this hour of a day of the world, the first being 1."""
        self.now = (BEGINNING.replace(hour=0) + timedelta(day - 1, hour * HOUR)).timestamp()
        self.w.event_occurred(CLOCK_EVENT, self.now)

    def later(self, seconds):
        self.now += seconds
        self.w.event_occurred(CLOCK_EVENT, self.now)

    def ask(self, program, who="/Agent", path="/App/tasks", **given):
        return execute(self.w, self.w.resolve(who), "call", {"path": path, "program": program, "with": given})

    def use(self, name, program=None):
        given = {"participant": ADA, "content": {"text": "hi"}} if name == "chat" else {"text": "mine"} if name == "tasks" else {}
        made = self.ask(program or defaults.COMPONENTS[name][2][0], path=f"/App/{name}", **given)
        if name == "chat":
            self.external("chat", SENT, object=made)
        return made

    def use_group(self, group):
        for name in defaults.COMPONENTS:
            if defaults.COMPONENTS[name][0] == group:
                self.use(name)

    def all_of(self, path, who="/Agent"):
        return self.ask("read", who, task=path if str(path).startswith("/") else f"/App/tasks/{path}")

    def state(self, path):
        return self.all_of(path)["state"]

    def introduced(self):
        """The paths of the tasks of the introduction that are there, in the order of their components."""
        return [path for path in map("/App/tasks/{}".format, self.names("/App/tasks")) if self.content(path)["group"]]

    def introduction(self):
        return [self.state(path) for path in self.introduced()]

    def listed(self, who="/Agent", **asked):
        found = self.ask("read", who, **asked)
        return [task["text"] for task in found["tasks"]], found["after"]

    def days(self):
        """The paths of the tasks of the day so far."""
        there = {path: self.content(path) for path in map("/App/tasks/{}".format, self.names("/App/tasks"))}
        return [path for path, task in there.items() if task["creator"] == {"object": "/App"} and not task["group"]]

    def of_the_day(self):
        """The components that these were about."""
        return [self.content(path)["target"].rpartition("/")[2] for path in self.days()]

    def fails(self, reason, *asked, **given):
        still = self.disk()
        with self.assertRaisesRegex(WorldError, reason):
            self.ask(*asked, **given)
        self.assertEqual(self.disk(), still)


class IntroductionTests(TasksCase):
    def test_the_first_group_is_there_and_claimed(self):
        self.w.begin()
        for given_a_time in (False, True):
            if given_a_time:
                self.clock(1, 10)
            self.assertEqual([name for name in self.w.programs(self.w.resolve("/App/tasks")) if name in ("create", "claim", "read")],
                             ["create", "claim", "read"])
            self.assertEqual((self.names("/App/tasks"), self.introduction()), (["1", "2", "3"], ["claimed"] * 3))
            self.assertEqual(self.listed(), ([TEXTS[name][0] for name in ("chat", "browser", "tasks")], None))
        self.assertEqual(self.listed("/other"), ([], None))
        found = self.all_of("/App/tasks/2")
        self.assertEqual((found["creator"], found["assigned_to"], found["claim"]["participant"]), ({"object": "/App"}, ME, ME))

    def test_each_task_has_a_link_to_its_component(self):
        self.begin()
        self.clock(4, 4)
        self.assertEqual([self.content(path)["text"] for path in self.introduced()], [texts[0] for texts in TEXTS.values()])
        for path, name in zip(self.introduced(), defaults.COMPONENTS, strict=True):
            self.assertEqual(self.w._followed(self.w.resolve(f"{path}/target")), self.w.resolve(f"/App/{name}"))

    def test_a_call_completes_a_task_and_nothing_else_does(self):
        self.begin()
        self.external("chat", MESSAGE, participant=ADA, content={"text": "hi"})
        self.ask("read", path="/App/chat", participant=ADA)
        self.ask("send", "/other", "/App/chat", participant=ADA, content={"text": "hi"})
        self.assertEqual((self.state(1), self.all_of(1)["done"]), ("claimed", None))
        self.later(60)
        self.use("chat")
        found = self.all_of(1)
        self.assertEqual((found["state"], found["done"]["path"], found["done"]["program"], found["done"]["time"]),
                         ("completed", "/App/chat", "send", self.now))
        self.assertEqual(self.listed()[0], [TEXTS[name][0] for name in ("browser", "tasks")])

    def test_a_group_appears_when_the_one_before_is_completed(self):
        self.begin()
        self.use("terminal")
        self.use("chat")
        self.use("browser")
        self.assertEqual(self.names("/App/tasks"), ["1", "2", "3"])
        self.use("tasks")
        self.assertEqual(self.introduction(), ["completed"] * 4 + ["claimed"] * 2)  # what was done before it appeared counts
        self.assertEqual(self.listed()[0], [TEXTS["calendar"][0], TEXTS["showcase"][0], "mine"])
        self.use("calendar")
        self.use("showcase")
        self.assertEqual(self.introduction(), ["completed"] * 6 + ["claimed"] * 2)

    def created_by(self, since):
        """Which program created each task after an execution, and what called it."""
        return {change.path: (one.program, one.caller) for one in self.w.executions(since) if one.path == "/App/tasks"
                for change in one.changed if change.how == "created" and change.path.startswith("/App/tasks/")}

    def test_a_task_is_created_when_it_appears(self):
        """By the App itself, for an event, and not by the call that led to it: so its signal is that of something new."""
        self.begin()
        self.use("chat")
        self.use("browser")
        self.assertEqual(self.names("/App/tasks"), ["1", "2", "3"])
        before = self.last()
        mine = self.use("tasks")
        [_, *made] = found = self.created_by(before)
        self.assertEqual((found[mine][0], [found[path] for path in made]), ("create", [("appear", None)] * 3))
        self.assertEqual(made, self.introduced()[3:])

    def test_a_group_appears_when_a_claim_completes_the_one_before(self):
        """That creates nothing, and nothing comes from outside: the tasks wait for the moment after it."""
        self.begin()
        path = self.ask("create", "/other", text="chess")
        self.use("chat")
        self.use("browser")
        self.ask("claim", task=path)
        self.assertEqual((len(self.introduced()), self.w.earliest_awaited_time()), (3, self.now))
        self.later(0)
        self.assertEqual(self.introduction(), ["completed"] * 3 + ["claimed"] * 3)

    def test_all_that_was_done_before_counts(self):
        self.begin()
        for name in ("moments", "group_chat", "terminal", "calendar", "showcase", "chat", "browser"):
            self.use(name)
        self.assertEqual(len(self.introduced()), 3)
        self.use("tasks")
        self.assertEqual((self.introduction(), "Space" in self.names()), (["completed"] * 8, True))

    def test_a_group_appears_on_its_day_at_the_latest(self):
        self.begin()
        for day, hour, there in ((2, 3.9, 3), (2, 4, 6), (4, 3.9, 6), (4, 4, 8)):
            before = self.last()
            self.clock(day, hour)
            self.assertEqual(self.introduction(), ["claimed"] * there)
            self.assertEqual(set(self.created_by(before).values()), {("day", None)} if hour == 4 else set())
        self.assertEqual([self.all_of(self.introduced()[at])["appears"] for at in (0, 3, 6)], [None, datetime(2026, 3, 3, 4).timestamp(), datetime(2026, 3, 5, 4).timestamp()])
        self.clock(400)
        self.assertEqual(self.introduction(), ["claimed"] * 8)

    def test_an_introduction_task_is_not_claimed_or_delivered(self):
        self.begin()
        self.fails("claimed", "claim", task="/App/tasks/1")
        self.fails("no task", "claim", task="/App/tasks/4")
        self.fails("not completed by acceptance", "create", delivers="/App/tasks/1")

    def test_something_is_there_once_all_is_completed(self):
        self.begin()
        for group in (1, 2, 3):
            self.assertEqual(self.names(), ["App", "Agent", "other"])
            self.use_group(group)
        self.assertEqual(self.names(), ["App", "Agent", "other", "Space"])  # nobody has read the tasks
        self.assertEqual({wait["program"] for wait in self.content("/App/tasks")["waits"]}, {"day"})  # nothing is left to look for
        self.assertEqual(self.listed()[0], ["mine"])
        self.clock(2, 4)
        self.listed()
        self.clock(3, 4)
        self.assertEqual((self.names(), self.content("/Space")),
                         (["App", "Agent", "other", "Space"], defaults.GIFT[1] | {"permissions": {"*": {"*": True}}}))
        self.assertEqual(self.introduction(), ["completed"] * 8)

    def test_objects_are_created_read_and_removed_there(self):
        self.begin()
        for group in (1, 2, 3):
            self.use_group(group)
        self.listed()
        other, space = self.w.resolve("/other"), "/Space"

        def ask(program, path=space, **arguments):
            return execute(self.w, other, "call", {"path": path, "program": program, "with": arguments})

        self.assertEqual(ask("read"), [])
        self.assertEqual(ask("create", name="poem", content={"text": "snow"}), "/Space/poem")
        self.assertEqual(ask("create", name="box"), "/Space/box")
        record, = [one for one in self.w.executions(object=self.w.resolve(space), program="create") if one.arguments["name"] == "poem"]
        self.assertEqual([(change.how, change.path) for change in record.changed], [("created", "/Space/poem")])
        self.assertEqual((ask("read"), ask("read", name="poem"), ask("read", name="box")), (["poem", "box"], {"text": "snow"}, {}))
        double = "def run(me, arguments):\n    return 2 * arguments['n']"
        ask("create", name="tool", content={"programs": {"double": double}})
        self.assertEqual((ask("double", "/Space/tool", n=4), ask("read", name="tool")), (8, {}))
        ask("remove", name="poem")
        self.assertEqual(self.names(space), ["box", "tool"])
        for program in ("read", "remove"):
            for name in ("poem", "../App", "."):
                with self.assertRaises(WorldError):
                    ask(program, name=name)
        self.assertEqual(self.w.programs(self.w.resolve(space), parameters=True)["remove"], defaults.GIFT[1]["parameters"]["remove"])

    def test_no_text_promises_anything(self):
        for text in (text for texts in TEXTS.values() for text in texts):
            self.assertIsNone(re.search(r"空间|Space|送|奖|礼|得到|必须|应该", text), text)

    def test_targets_that_are_not_there(self):
        self.w.close()
        self.store.close()
        self.w, self.COMPONENTS, self.base = None, (CHAT, TASKS), self.base / "again"
        self.base.mkdir()
        self.open()
        programs_of = {"programs": {"go": source("for step in ('..', 'App', 'tasks', a['number'], 'target'):\n    here = me.move(step)\nreturn here")}}
        create_initial_objects(self.w, self.COMPONENTS)
        mover = self.add("mover", programs_of)
        self.w.begin()
        self.assertEqual(self.names("/App/tasks"), ["1", "2", "3"])
        self.assertEqual(execute(self.w, mover, "go", {"number": "1"}), "/App/chat")
        with self.assertRaisesRegex(WorldError, "contains no 'target'"):
            execute(self.w, self.add_later("second", programs_of), "go", {"number": "2"})

    def add_later(self, name, content):
        with self.w._changing():
            return self.w._create(None, name, content)


class WhatCameAboutTests(TasksCase):
    """With all components as they are: a call begins what is done outside of the world, and what became of it is told later."""

    COMPONENTS = COMPONENTS

    def begin(self):
        super().begin()
        self.external("chat", NAMED, participant=BOB, content={"name": "the agent"})  # who the App is there
        self.external("terminal", ALLOW, participant=OWNER, object="/App/terminal", content={"program": "execute"})

    def sends(self, name, to=ADA):
        given = {"chat": {"participant": to, "content": "hi"}, "browser": {"url": "https://example.com/"}, "moments": {"content": "hi"}, "terminal": {"command": "date"},
                 "showcase": {"title": "a poem", "kind": "text", "body": "snow"}}[name]
        return self.ask(defaults.COMPONENTS[name][2][0], path=f"/App/{name}", **given)

    def became(self, name, made, done):
        """It is known what became of what was sent out."""
        if name == "terminal":
            self.external(name, ENDED if done else FAILED, object="/App/terminal",
                          content={"number": made, "exit_code": 0, "output": "snow"} if done else {"number": made, "reason": "no shell"})
        elif name == "browser":
            self.external(name, OPENED if done else NOT_OPENED, object=made, content={"title": None, "text": "snow"} if done else {"reason": "no answer"})
        else:
            self.external(name, SENT if done else NOT_SENT, object=made, content={} if done else {"reason": "no"})

    def test_what_was_not_done_completes_no_task(self):
        self.begin()
        self.clock(4, 4)  # all have appeared
        for name in ("chat", "browser", "moments", "terminal", "showcase"):
            with self.subTest(name):
                task = self.introduced()[list(defaults.COMPONENTS).index(name)]
                failed, made = self.sends(name), self.sends(name)
                self.assertEqual(self.state(task), "claimed")  # nothing is known yet
                self.became(name, failed, False)
                self.assertEqual((self.state(task), self.all_of(task)["done"]), ("claimed", None))
                self.became(name, made, True)
                self.assertEqual((self.state(task), self.all_of(task)["done"]["path"]), ("completed", f"/App/{name}"))
                self.became(name, self.sends(name), False)  # and so it stays
                self.assertEqual(self.state(task), "completed")

    def test_what_is_said_to_oneself_completes_no_task(self):
        super().begin()
        said = self.sends("chat", BOB)  # as in a world of an earlier version, where it could be sent
        self.external("chat", NAMED, participant=BOB, content={"name": "the agent"})
        self.became("chat", said, True)
        self.assertEqual((self.state(1), self.all_of(1)["done"]), ("claimed", None))
        self.became("chat", self.sends("chat", ADA), True)
        self.assertEqual(self.state(1), "completed")

    def test_the_same_for_a_task_of_a_participant(self):
        self.begin()
        made = self.ask("create", "/other", text="say hi", done_when={"object": "/App/chat", "program": "send"}, attached={"name": "prize", "content": {}})
        self.ask("claim", task=made)
        self.became("chat", self.sends("chat"), False)
        self.assertEqual((self.state(made), "prize" in self.names()), ("claimed", False))
        self.became("chat", self.sends("chat"), True)
        self.assertEqual((self.state(made), "prize" in self.names()), ("completed", True))

    def test_a_request_is_all_that_can_be_done(self):
        self.begin()
        self.clock(4, 4)
        self.ask("request", path="/App/terminal", command="date")
        self.assertEqual(self.state(self.introduced()[3]), "completed")


class TaskOfTheDayTests(TasksCase):
    def morning(self, day):
        self.clock(day, 4)
        return self.of_the_day()

    def test_none_before_the_morning_after_the_last_group(self):
        self.begin()
        self.assertEqual([len(self.morning(day)) for day in range(2, 7)], [0, 0, 0, 1, 2])

    def test_it_comes_the_morning_after_the_introduction_and_is_replaced(self):
        self.begin()
        for group in (1, 2, 3):
            self.use_group(group)
        self.assertEqual(self.of_the_day(), [])
        first = self.morning(2)
        self.assertEqual(first, ["chat"])  # each was used on one day; it is the one not used for longest
        number = self.days()[-1]
        self.assertEqual(self.listed()[0][0], TEXTS["chat"][1])
        self.assertEqual(self.state(number), "claimed")
        self.clock(3, 3.9)
        self.assertEqual((self.state(number), self.of_the_day()), ("claimed", first))
        self.clock(3, 4)
        self.assertEqual((self.state(number), len(self.of_the_day())), ("expired", 2))
        self.assertNotIn(TEXTS["chat"][1], self.listed()[0])
        self.use("chat")
        self.assertEqual(self.state(number), "expired")

    def test_it_is_completed_by_a_call_after_it_appeared(self):
        self.begin()
        for group in (1, 2, 3):
            self.use_group(group)
        self.clock(2, 3)
        for name in defaults.COMPONENTS:
            if name != "tasks":
                self.use(name)
        self.assertEqual(self.morning(2), ["tasks"])
        number = self.days()[-1]
        self.assertEqual(self.content(number)["text"], TEXTS["tasks"][1])
        self.assertEqual(self.all_of(number, "/other")["state"], "claimed")
        self.listed()
        self.assertEqual(self.all_of(number, "/other")["state"], "completed")
        self.clock(5)
        self.assertEqual(self.all_of(number, "/other")["state"], "completed")

    def test_the_least_used_first_and_never_the_same_two_days_running(self):
        self.begin()
        for day in (1, 2):
            self.clock(day, 11)
            for name in defaults.COMPONENTS:
                if name not in ("terminal", "moments"):
                    self.use(name)
        self.use("terminal")
        days = [self.morning(day)[-1] for day in range(3, 9)]  # the last group appeared on day 2
        self.assertEqual(days, ["moments", "terminal", "moments", "terminal", "chat", "browser"])

    def test_two_for_each_and_then_none(self):
        self.begin()
        for day in range(2, 30):
            self.morning(day)
        found = self.of_the_day()
        self.assertEqual(sorted(found), sorted([*defaults.COMPONENTS] * 2))
        self.assertTrue(all(one != other for one, other in zip(found, found[1:])))
        self.assertEqual({self.content(path)["text"] for path in self.days()},
                         {text for texts in TEXTS.values() for text in texts[1:]})
        self.clock(500)
        self.assertEqual(len(self.of_the_day()), 16)

    def test_none_about_what_was_used_on_three_days(self):
        self.begin()
        for day in (1, 2, 3):
            self.clock(day, 12)
            for name in defaults.COMPONENTS:
                if name != "browser":
                    self.use(name)
        self.assertEqual(self.of_the_day(), ["browser"])  # of day 3
        self.assertEqual([len(self.morning(day)) for day in range(4, 7)], [1, 2, 2])  # not two days running, and twice
        self.use("browser")
        self.listed()
        for day in range(7, 12):
            self.morning(day)
        self.assertEqual(self.of_the_day(), ["browser"] * 2)
        self.assertIsNone(self.w.earliest_awaited_time())  # no more mornings

    def test_what_can_be_tuned(self):
        for days, expected in ((3, True), (2, False)):
            with self.subTest(days), mock.patch.object(defaults, "DAYS_UNTIL_FAMILIAR", days):
                self.begin()
                for group in (1, 2, 3):
                    self.use_group(group)
                self.clock(2, 3)
                for name in defaults.COMPONENTS:
                    self.use(name)
                self.assertEqual(bool(self.morning(2)), expected)
            self.doCleanups()
            self.setUp()
        with mock.patch.object(defaults, "MORNING", 6), mock.patch.object(defaults, "TASKS_OF_THE_DAY", 3):
            self.begin()
            self.clock(2, 5)
            self.assertEqual(len(self.introduced()), 3)
            for day in range(2, 20):
                self.clock(day, 6)
            self.assertEqual(len(self.of_the_day()), 3)

    def test_a_clock_that_jumps_brings_one(self):
        self.begin()
        self.clock(20, 12)
        self.assertEqual(len(self.of_the_day()), 1)
        self.clock(21, 3.9)
        self.assertEqual(len(self.of_the_day()), 1)
        self.clock(21, 4)
        self.assertEqual(len(self.of_the_day()), 2)


class CommissionTests(TasksCase):
    def setUp(self):
        super().setUp()
        self.begin()

    def comes(self, participant, kind="create", object=None, **content):
        self.external("tasks", kind, participant=participant, object=object, content=content or None)
        return self.w.path(self.w.resolve("/App/tasks")) + "/" + self.names("/App/tasks")[-1]

    def test_a_task_of_the_agent_itself(self):
        path = self.ask("create", text="chess")
        self.assertEqual(path, "/App/tasks/4")
        found = self.all_of(path)
        self.assertEqual({name: found[name] for name in ("state", "text", "creator", "assigned_to", "appears", "open_until")},
                         {"state": "open", "text": "chess", "creator": ME, "assigned_to": None, "appears": self.now, "open_until": self.now + 7 * DAY})
        self.ask("claim", task=path)
        self.assertEqual((self.state(path), self.all_of(path)["claim"]), ("claimed", {"participant": ME, "time": self.now, "until": self.now + 3 * DAY}))
        accepted = self.ask("create", delivers=path, target="/other")
        self.assertEqual((self.state(path), self.state(accepted)), ("completed", "completed"))
        self.assertEqual(len(self.listed()[0]), 2)  # of the introduction; creating a task completed one

    def test_a_task_of_somebody_outside(self):
        path = self.comes(ADA, text="draw a cat")
        self.assertEqual(self.ask("read")["tasks"][-1], {"task": path, "text": "draw a cat", "creator": ADA, "state": "open"})
        self.ask("claim", task=path)
        self.fails("'claimed'", "claim", "/other", task=path)
        self.refused({"component": "tasks", "kind": "claim", "participant": BOB, "content": None, "object": path})
        mine = self.ask("create", text="chess")
        self.comes(BOB, "claim", mine)
        self.assertEqual((self.all_of(mine)["claim"]["participant"], self.state(mine)), (BOB, "claimed"))

    def test_a_task_that_comes_in_twice_is_created_once(self):
        self.assertEqual(comes_twice(self, "tasks", "create", participant=ADA, content={"text": "a"}), "/App/tasks/4")
        self.assertEqual(len(self.names("/App/tasks")), 4)
        self.comes(ADA, text="a")
        self.comes(ADA, text="a")
        self.assertEqual(self.listed("/other")[0], ["a"] * 3)
        self.ask("claim", "/other", task="/App/tasks/4")
        delivered = self.ask("create", "/other", delivers="/App/tasks/4")
        self.assertEqual(comes_twice(self, "tasks", "create", participant=ADA, content={"text": "a"}), "/App/tasks/4")
        self.comes(ADA, "claim", delivered)
        self.assertEqual(self.state("/App/tasks/4"), "completed")

    def test_the_tasks_say_what_happened(self):
        self.assertEqual(gave(self, "tasks", lambda: self.comes(ADA, text="a")), [{"kind": "create", "object": "/App/tasks/4"}])
        self.assertEqual(gave(self, "tasks", lambda: self.comes(BOB, "claim", "/App/tasks/4")), [{"kind": "claim", "object": "/App/tasks/4"}])
        self.assertEqual(gave(self, "tasks", lambda: self.comes(BOB, delivers="/App/tasks/4")), [{"kind": "create", "object": "/App/tasks/5"}])

    def test_a_task_that_is_to_appear_later_is_created_then(self):
        def comes():
            [said] = gave(self, "tasks", lambda: self.external("tasks", "create", participant=ADA, object=None, content=asked()))
            self.assertEqual((said["kind"], said["object"]), ("create", "/App/tasks"))  # it is no object yet, and this is where it can be read
            self.assertEqual(self.ask("read", **said["read"])["text"], "a")
            return said["read"]["task"]

        def asked():
            return {"text": "a", "appears": self.now + HOUR, "target": "/App/chat", "assigned_to": OTHER}

        for name, creates in (("the agent", lambda: self.ask("create", **asked())), ("somebody outside", comes)):
            with self.subTest(name):
                before = self.last()
                path = creates()
                number = path.rpartition("/")[2]
                self.assertNotIn(number, self.names("/App/tasks"))
                found = self.all_of(path)
                self.assertEqual({name: found[name] for name in ("task", "text", "state", "appears", "target", "done")},
                                 {"task": path, "text": "a", "state": "not appeared", "appears": self.now + HOUR, "target": "/App/chat", "done": None})
                self.fails("not appeared", "claim", "/other", task=path)
                self.fails("not claimed by", "create", "/other", delivers=path)
                self.later(HOUR - 1)
                self.assertNotIn(number, self.names("/App/tasks"))
                self.assertNotIn(path, [task["task"] for task in self.ask("read", "/other")["tasks"]])
                self.later(1)
                self.assertEqual((self.created_by(before), self.state(path)), ({path: ("due", None)}, "open"))
                self.assertEqual(self.w._followed(self.w.resolve(f"{path}/target")), self.w.resolve("/App/chat"))
                self.assertIn(path, [task["task"] for task in self.ask("read", "/other")["tasks"]])
                self.ask("claim", "/other", task=path)
                self.ask("create", "/other", delivers=path)

    def test_a_path_from_where_the_reader_is_names_what_is_to_appear(self):
        path = self.ask("create", text="a", appears=self.now + HOUR)
        with self.w._changing():
            self.w._change(self.w.resolve("/other"), {"programs": {"call": CALL, "go": source("for step in ('App', 'tasks'):\n    me.move(step)")}})
        execute(self.w, self.w.resolve("/other"), "go", {})
        self.assertEqual(self.ask("read", "/other", task=path.rpartition("/")[2])["state"], "not appeared")
        self.fails("no task", "read", "/other", task="99")

    def test_what_a_later_task_is_about_can_be_gone_by_then(self):
        with self.w._changing():
            self.w._create(None, "thing", {})
        path = self.ask("create", text="a", appears=self.now + HOUR, target="/thing")
        with self.w._changing():
            self.w._remove(self.w.resolve("/thing"))
        self.later(HOUR)
        self.assertEqual((self.state(path), self.names(path)), ("open", []))

    def test_others_are_told_of_a_task_when_it_appears(self):
        me = life_tasks._Reader(self.w)
        path = self.ask("create", text="for bob", assigned_to=BOB, appears=self.now + HOUR)
        self.assertEqual((list(programs.told_to(me, BOB)), programs.told_of(me, path.rpartition("/")[2])), ([], None))
        self.later(HOUR)
        self.assertEqual([one["task"] for one in programs.told_to(me, BOB)], [path])

    created_by = IntroductionTests.created_by

    def test_a_task_assigned_to_one(self):
        path = self.comes(ADA, text="for bob", assigned_to=BOB)
        self.fails("assigned to another", "claim", task=path)
        self.assertNotIn("for bob", self.listed()[0])
        self.comes(BOB, "claim", path)
        self.assertEqual(self.state(path), "claimed")
        path = self.ask("create", "/other", text="for you", assigned_to=ME)
        self.assertEqual(self.listed()[0][3], "for you")  # after the introduction, which was assigned before
        self.ask("claim", task=path)

    def test_times_that_are_over(self):
        path = self.comes(ADA, text="a")
        long = self.comes(ADA, text="b", open_until=self.now + 20 * DAY, deliver_within=HOUR)
        self.external("tasks", "create", participant=ADA, object=None, content={"text": "c", "appears": self.now + DAY})
        late = "/App/tasks/6"
        self.assertEqual([self.state(one) for one in (path, long, late)], ["open", "open", "not appeared"])
        self.assertEqual(self.listed("/other")[0], ["a", "b"])
        self.fails("not appeared", "claim", task=late)
        self.ask("claim", task=long)
        self.assertEqual(self.listed("/other")[0], ["a"])
        self.later(HOUR)
        self.assertEqual((self.state(long), self.listed("/other")[0]), ("open", ["a", "b"]))
        self.fails("not claimed by", "create", delivers=long)
        self.later(DAY)
        self.assertEqual(self.listed("/other")[0], ["a", "b", "c"])
        self.later(5 * DAY)
        self.ask("claim", task=path)
        self.ask("claim", "/other", task=long)
        self.later(2 * DAY)
        self.assertEqual([self.state(one) for one in (path, long, late)], ["claimed", "open", "expired"])
        self.later(2 * DAY)
        self.assertEqual(self.state(path), "expired")
        self.fails("expired", "claim", "/other", task=path)
        self.assertEqual(self.listed("/other")[0], ["b"])

    def test_what_is_not_right_is_refused(self):
        for reason, given in (("text", {}), ("text", {"text": " "}), ("open until", {"text": "a", "open_until": self.now}),
                              ("above 0", {"text": "a", "deliver_within": 0}), ("finite", {"text": "a", "appears": "now"}),
                              ("no object", {"text": "a", "assigned_to": {"object": "/nobody"}}), ("participant", {"text": "a", "assigned_to": "ada"}),
                              ("no program", {"text": "a", "done_when": {"object": "/App/chat", "program": "x"}}),
                              ("no task", {"delivers": "77"}), ("cannot name", {"text": "a", "attached": {"name": "a/b", "content": {}}}),
                              ("startup", {"text": "a", "attached": {"name": "a", "content": {"startup": "go"}}})):
            with self.subTest(given):
                self.fails(reason, "create", **given)
        for path in ("/App/chat", "/App/tasks", "/App/tasks/1/target", "/nothing", "77"):
            with self.subTest(path):
                self.fails("no task", "claim", task=path)
                self.fails("no task", "read", task=path)

    def test_who_it_is_cannot_be_said(self):
        for name in ("participant", "creator", "claim"):
            self.fails(name, "create", text="a", **{name: ADA})
            self.refused({"component": "tasks", "kind": "create", "participant": BOB, "content": {"text": "a", name: ADA}, "object": None})
        path = self.ask("create", text="a")
        self.fails("participant", "claim", task=path, participant=ADA)
        self.fails("does not let", "receive", component="tasks", kind="create", participant=ADA, content={"text": "a"}, object=None)
        for program, given in (("note", {"creator": ADA}), ("tell", {}), ("point", {})):
            self.fails("does not let", program, path=path, **given)
        self.assertEqual(self.all_of(path)["creator"], ME)
        for wrong in (None, {"platform": "mail"}, ME):
            self.refused({"component": "tasks", "kind": "create", "participant": wrong, "content": {"text": "a"}, "object": None})

    def test_every_participant_is_handled_alike(self):
        runs = []
        for participant in ({"platform": "app", "account": "owner"}, {"platform": "app", "account": "agent"}):
            before = self.last()
            path = self.comes(participant, text="a")
            self.ask("claim", "/other", task=path)
            self.comes(participant, "claim", self.ask("create", "/other", delivers=path))
            self.assertEqual(self.state(path), "completed")
            runs.append([(re.sub(r"\d+", "N", record.path), record.program, record.object == self.w.resolve("/App/tasks"))
                         for record in self.w.executions(before)])
        self.assertEqual(*runs)
        self.assertIn(("/App", "receive", False), runs[0])

    def test_the_agent_and_somebody_outside_reach_the_same_programs(self):
        before = self.last()
        self.ask("create", text="a")
        own = self.steps(before)
        before = self.last()
        self.comes(ADA, text="a")
        outside = self.steps(before)
        self.assertEqual([re.sub(r"\d+", "N", str(step)) for step in own[1:]], [re.sub(r"\d+", "N", str(step)) for step in outside[2:]])
        self.assertEqual(own[1], ("/App/tasks", "create"))

    def test_a_task_that_a_call_completes(self):
        path = self.ask("create", "/other", text="write", done_when={"object": "/App/chat", "program": "send"},
                        attached={"name": "pen", "content": {"ink": 1}})
        self.refused({"component": "tasks", "kind": "claim", "participant": BOB, "content": None, "object": path})
        self.use("chat")  # at the same time, but before the claim
        self.ask("claim", task=path)
        self.assertEqual(self.state(path), "claimed")
        self.fails("not completed by acceptance", "create", delivers=path)
        self.use("chat")
        self.clock(5)
        self.assertEqual((self.content("/pen")["ink"], self.state(path)), (1, "completed"))

    def test_a_call_after_the_time_to_deliver_is_too_late(self):
        path = self.ask("create", "/other", text="write", done_when={"object": "/App/chat", "program": "send"})
        self.ask("claim", task=path)
        self.later(3 * DAY)
        self.use("chat")
        self.assertEqual(self.state(path), "open")

    def test_a_target(self):
        path = self.ask("create", text="look", target="/App/chat")
        self.assertEqual(self.w._followed(self.w.resolve(f"{path}/target")), self.w.resolve("/App/chat"))
        there = self.names("/App/tasks")
        self.fails("there is no object '/App/nothing'", "create", text="look", target="/App/nothing")
        self.assertEqual(self.names("/App/tasks"), there)


class AcceptanceTests(TasksCase):
    def setUp(self):
        super().setUp()
        self.begin()

    def delivered(self, **given):
        """A task of another object that the agent claimed and delivered, and the task to accept it."""
        path = self.ask("create", "/other", text="a pen", **given)
        self.ask("claim", task=path)
        return path, self.ask("create", delivers=path, target="/App/chat", text="done")

    def test_it_is_accepted(self):
        path, acceptance = self.delivered()
        found = self.all_of(acceptance, "/other")
        self.assertEqual({name: found[name] for name in ("state", "text", "creator", "assigned_to", "delivers", "target", "open_until")},
                         {"state": "open", "text": "done\n领取即认可。", "creator": ME, "assigned_to": OTHER, "delivers": path, "target": "/App/chat",
                          "open_until": self.now + 3 * DAY})
        self.assertEqual(self.names(acceptance), ["delivers", "target"])
        self.assertEqual(self.listed("/other")[0], ["done\n领取即认可。", "a pen"])
        self.assertEqual((self.state(path), self.all_of(path)["delivery"]["task"]), ("claimed", acceptance))
        self.fails("not answered yet", "create", delivers=path)
        self.fails("assigned to another", "claim", task=acceptance)
        self.ask("claim", "/other", task=acceptance)
        self.assertEqual((self.state(path), self.state(acceptance)), ("completed", "completed"))
        self.assertEqual(self.all_of(path)["done"], {"task": acceptance, "time": self.now})
        self.assertEqual(self.listed("/other"), ([], None))
        self.fails("completed", "claim", "/other", task=path)

    def test_no_answer_accepts(self):
        path, acceptance = self.delivered(open_until=self.now + HOUR, deliver_within=HOUR)
        self.later(3 * DAY - 1)
        self.assertEqual(self.state(path), "claimed")
        self.later(1)
        self.assertEqual((self.state(path), self.state(acceptance)), ("completed", "expired"))
        self.fails("expired", "claim", "/other", task=acceptance)

    def test_it_is_returned_and_delivered_again(self):
        path, acceptance = self.delivered(deliver_within=5 * DAY, attached={"name": "pen", "content": {}})
        self.ask("create", "/other", text="unrelated", target=acceptance)
        self.assertIsNone(self.all_of(path)["delivery"]["returned"])
        answer = self.ask("create", "/other", text="no ink", target=acceptance, assigned_to=ME)
        self.assertEqual(self.all_of(path)["delivery"]["returned"], answer)
        self.assertIn("no ink", self.listed()[0])
        self.later(3 * DAY)
        self.assertEqual((self.state(path), "pen" in self.names()), ("claimed", False))
        again = self.ask("create", delivers=path)
        self.ask("claim", "/other", task=again)
        self.assertEqual((self.state(path), "pen" in self.names()), ("completed", True))

    def test_it_is_returned_and_the_time_is_over(self):
        path, acceptance = self.delivered(open_until=self.now + 4 * DAY)
        self.ask("create", "/other", text="no ink", target=acceptance, assigned_to=ME)
        self.later(3 * DAY)
        self.assertEqual(self.state(path), "open")
        self.assertIn("a pen", self.listed()[0])
        self.later(DAY)
        self.assertEqual(self.state(path), "expired")

    def test_an_old_delivery_is_not_accepted(self):
        path, acceptance = self.delivered(deliver_within=HOUR)
        self.ask("create", "/other", text="no ink", target=acceptance, assigned_to=ME)
        self.later(HOUR)
        self.ask("claim", task=path)
        self.fails("claimed or delivered again", "claim", "/other", task=acceptance)

    def test_only_who_claimed_it_delivers(self):
        path = self.ask("create", "/other", text="a pen")
        self.fails("not claimed by", "create", delivers=path)
        self.ask("claim", task=path)
        self.fails("not claimed by", "create", "/other", delivers=path)
        self.fails("for the creator", "create", delivers=path, assigned_to=ADA)
        acceptance = self.ask("create", delivers=path)
        self.fails("not completed by acceptance", "create", delivers=acceptance)

    def test_what_is_attached_is_there_when_it_is_completed(self):
        given = {"attached": {"name": "pen", "content": {"ink": 1}}}
        path, acceptance = self.delivered(**given)
        self.assertEqual(self.all_of(path)["attached"], given["attached"])
        self.assertNotIn("attached", self.ask("read")["tasks"][-1])
        self.assertNotIn("pen", self.names())
        self.ask("claim", "/other", task=acceptance)
        self.assertEqual((self.content("/pen")["ink"], self.all_of(path)["attached"]["path"]), (1, "/pen"))
        path, _ = self.delivered(**given)
        self.later(3 * DAY)  # nobody answers, and nobody reads
        self.assertEqual(self.content("/pen 2")["ink"], 1)
        self.later(3 * DAY)
        self.assertEqual(self.names().count("pen"), 1)
        self.assertNotIn("pen 3", self.names())
        path = self.ask("create", "/other", text="a pen", **given)
        self.ask("claim", task=path)
        self.later(8 * DAY)
        self.assertEqual((self.state(path), "pen 3" in self.names()), ("expired", False))


class ReadingTests(TasksCase):
    def setUp(self):
        super().setUp()
        self.begin()
        for name in ("chat", "browser", "tasks"):
            self.use(name)  # it creates "mine", number 4

    def test_the_order_and_a_part_at_a_time(self):
        for text, given in (("open", {}), ("assigned", {"assigned_to": ME}), ("taken", {}), ("open too", {}), ("for ada", {"assigned_to": ADA})):
            self.ask("create", "/other", text=text, **given)
        self.ask("claim", task="/App/tasks/10")
        everything = [TEXTS[name][0] for name in ("terminal", "calendar", "showcase")] + ["assigned", "taken", "mine", "open", "open too"]
        self.assertEqual(self.listed(), (everything, None))
        self.assertEqual(self.ask("read", limit=5)["tasks"][-1], {"task": "/App/tasks/10", "text": "taken", "creator": OTHER, "state": "claimed"})
        for limit in range(1, 9):
            found, after = [], None
            while True:
                texts, after = self.listed(limit=limit, after=after)
                found += texts
                if after is None:
                    break
                self.assertEqual(len(texts), limit)
            self.assertEqual(found, everything)
        for wrong in ({"limit": 0}, {"limit": 101}, {"limit": True}, {"after": 3}, {"after": "x 3"}, {"before": 1}, {"task": "9", "limit": 3}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.listed(**wrong)

    def test_a_few_of_thousands_are_read_without_the_others(self):
        tasks = self.w.resolve("/App/tasks")
        with mock.patch("os.fsync"), self.w._changing():
            own = self.w.content(tasks)
            for number in range(10, 5001):
                creator = ADA if number % 2 else OTHER
                task = programs._fields(str(number), creator, appears=self.now, open_until=self.now + DAY, deliver_within=DAY)
                self.store.create(tasks.key, str(number), programs._task(task, tasks.id))
                programs._place(own, str(number), task)
            self.store.change(tasks.key, own | {"tasks": 5000})
        read, content, before = set(), self.store.content, self.last()
        with mock.patch.object(self.store, "content", lambda key: read.add(key) or content(key)), \
                mock.patch.object(self.store, "components", side_effect=AssertionError("read every task")):
            self.assertEqual(self.listed(limit=3, after="created 9"), (["10", "11", "12"], "open 12"))
            self.assertEqual(self.listed(limit=2, after="open 4998"), (["4999", "5000"], None))
            self.assertEqual(self.listed("/other", limit=2, after="created 4998"), (["5000", "mine"], "open 4"))
            self.ask("claim", task="/App/tasks/4000")
            self.ask("create", text="new")
        self.assertLess(len(read), 30)
        self.assertLess(self.last() - before, 60)
        self.later(DAY)
        self.assertEqual(self.listed("/other")[0], ["mine", "new"])


class WorldTests(TasksCase):
    def test_the_world_is_opened_again(self):
        self.begin()
        path = self.ask("create", "/other", text="a pen", attached={"name": "pen", "content": {}})
        self.ask("claim", task=path)
        self.ask("create", delivers=path)
        contents, awaited = [self.content(f"/App/tasks/{name}") for name in self.names("/App/tasks")], self.content("/App/tasks")["waits"]
        self.assertEqual({wait["program"] for wait in awaited}, {"day", "due", "appear"})
        self.open()
        self.w.begin()
        self.assertEqual([self.content(f"/App/tasks/{name}") for name in self.names("/App/tasks")], contents)
        self.assertEqual(self.content("/App/tasks")["waits"], awaited)
        self.clock(4, 10)
        self.assertEqual((self.introduction()[-1], "pen" in self.names()), ("claimed", True))
        self.open()
        self.clock(5, 4)
        self.assertEqual(len(self.of_the_day()), 1)

    def test_nothing_happens_without_an_event(self):
        self.begin()
        self.use("tasks")
        still = self.disk()
        self.w.begin()
        self.w.earliest_awaited_time()
        everything = [self.content(f"/App/tasks/{name}") for name in self.names("/App/tasks")]
        self.assertEqual((len(everything), self.disk()), (4, still))

    def test_a_world_of_an_earlier_version(self):
        """There every task was an object from the beginning. What had appeared stays, and what had not appears when it is time, by the same event as in a new world."""
        self.begin()
        self.use("chat")
        self.use("showcase")
        self.later(HOUR)
        path = self.ask("create", "/other", text="a pen", target="/App/chat")
        tasks, later = self.w.resolve("/App/tasks"), {}
        with self.w._changing():
            own = self.w.content(tasks)
            calls = [[] for _ in defaults.GROUPS_APPEAR_ON]
            for name, (group, text, first, _) in defaults.COMPONENTS.items():
                call = {"object": f"/App/{name}", "programs": list(first)}
                calls[group - 1].append(call)
                if group > 1:
                    own["tasks"] += 1
                    later[str(own["tasks"])] = programs._fields(text, {"object": "/App"}, target=f"/App/{name}", assigned_to=ME, done_when=call, group=group,
                                                                claim={"participant": ME, "time": None, "after": 0, "until": None})
            own["tasks"] += 1
            late = str(own["tasks"])
            later[late] = programs._fields("late", OTHER, target="/App/chat", appears=self.now + HOUR, open_until=self.now + DAY, deliver_within=DAY)
            for number, task in later.items():
                self.store.create(tasks.key, number, programs._task(task, tasks.id))
                programs._place(own, number, task)
            del own["coming"]
            self.w._change(tasks, own | {"introduction": calls})
            for wait in own["waits"]:
                if wait["program"] == "appear":
                    self.w._cancel_wait(tasks, wait)
        with self.w.upgrading() as state:
            state.change(tasks, self.w.content(tasks) | {"coming": {}})
            state.begins(tasks, TASKS.renewed)
        self.w.begin()
        self.assertEqual((self.names("/App/tasks"), self.introduction(), self.state(late)), (["1", "2", "3", path.rpartition("/")[2]], ["completed", "claimed", "claimed"], "not appeared"))
        self.assertEqual(self.listed()[0], [TEXTS["browser"][0], TEXTS["tasks"][0], "a pen"])
        self.use("browser")
        self.use("tasks")
        self.assertEqual(self.introduction(), ["completed"] * 3 + ["claimed"] * 2 + ["completed"])
        self.assertFalse(set(later) & {path.rpartition("/")[2] for path in self.introduced()})
        self.later(HOUR)
        self.assertEqual((self.state(late), self.w._followed(self.w.resolve(f"/App/tasks/{late}/target"))), ("open", self.w.resolve("/App/chat")))
        self.clock(4, 4)
        self.assertEqual(len(self.introduced()), 8)

    def test_a_world_that_did_not_begin(self):
        """An Agent without a model has one. There is no introduction until it begins, also if an earlier version stored it."""
        tasks = self.w.resolve("/App/tasks")
        for stored in (self.content("/App/tasks")["introduction"], []):
            with self.w._changing():
                self.w._change(tasks, self.w.content(tasks) | {"introduction": stored})
            self.assertEqual((programs.introduction(life_tasks._Reader(self.w)), self.names("/App/tasks")), ({}, []))
        self.begin()
        self.assertEqual((len(programs.introduction(life_tasks._Reader(self.w))), self.names("/App/tasks")), (8, ["1", "2", "3"]))

    def test_the_source(self):
        """Nothing goes on by itself, no participant is special, and no other component knows of the tasks."""
        for file in sorted((APP / "tasks").glob("*.py")):
            tree = ast.parse(file.read_text(encoding="utf-8"))
            imported = {name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names}
            imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
            self.assertFalse(imported & {"time", "threading", "asyncio", "sched"}, file.name)
            called = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            self.assertFalse(called & {"now", "utcnow", "today", "sleep", "monotonic"}, file.name)
            code = file.read_text(encoding="utf-8")
            if file.name == "defaults.py":  # what an agent reads is no part of what is executed
                code = "\n".join(line for line in code.splitlines() if TEXTS["chat"][0] not in line)
            self.assertIsNone(re.search(r"owner|master|principal|human|\bmain\b|\buser\b|主人", code, re.IGNORECASE), file.name)
        for file in sorted(APP.glob("*.py")):
            if file.name != "initial_state.py":
                self.assertNotRegex(file.read_text(encoding="utf-8"), r"app\.tasks|App/tasks|[\"']tasks[\"']", file.name)

    def test_the_names_used_are_those_of_the_app(self):
        for component in COMPONENTS:
            _, _, first, days = defaults.COMPONENTS[component.name]
            for program in (*first, *(program for _, own in days for program in own or ())):
                self.assertIn(program, component.content("1")["programs"], component.name)
        self.assertEqual(programs.AGENT, f"/{AGENT}")
        self.assertEqual(list(defaults.COMPONENTS), ["chat", "browser", "tasks", "terminal", "calendar", "showcase", "moments", "group_chat"])


class WithoutTasksTests(TasksCase):
    COMPONENTS = (CHAT,)

    def test_the_chat_works_without_them(self):
        self.begin()
        self.assertEqual(self.names("/App"), ["chat"])
        self.external("chat", MESSAGE, participant=ADA, content={"text": "hi"})
        self.assertEqual(self.use("chat"), "/App/chat/mail:ada/2")
        self.assertEqual(len(self.sent), 1)


if __name__ == "__main__":
    unittest.main()
