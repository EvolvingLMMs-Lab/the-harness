"""Participants decide who may call the programs of the App (harness_agent.app.consent): whose consent counts is in the content of each object, the Agent has
no part in it, and where it has to ask first a command is executed only if it is allowed."""

from __future__ import annotations

import unittest

from test_agent_app import OWNER, AppCase  # first: it finds the packages

from harness_agent.agent.initial import _create as CREATE
from harness_agent.app import AGENT_STORAGE, COMPONENTS, STORAGE, InitialAgent, ObjectStore, create_initial_objects, exchanged, natives
from harness_agent.app.consent import (ALLOW, ALLOW_ONCE, ANSWERED, CONSENT, CONSENTING, CONSENTS, DECIDED, PERMIT, REFUSE, RENEWED, REQUEST, WITHDRAW)
from harness_agent.app.terminal import CONNECT, ENDED, KEPT, workspace_name
from harness_agent.world import EXTERNAL_EVENT, NoSuchProgram, Refused, WorldError
from test_world_objects import execute
from test_world_programs import CALL, source

ADA, BO = {"platform": "mail", "account": "ada"}, {"platform": "harness", "account": "bo"}
T = "/App/terminal"
PAPERS, FAR = {"folder": "/papers"}, {"ssh": {"target": "ada@far", "port": 22, "folder": "/home/ada"}}
P, F = (f"{T}/{workspace_name(place)}" for place in (PAPERS, FAR))
MAKE = source("return me.create_at_top_level(a['name'], a['content'])")


class ConsentCase(AppCase):
    OWNER = OWNER
    AGENT = InitialAgent(lambda app: {"programs": {"call": CALL, "make": MAKE}, "memory": "kept"})

    def setUp(self):
        super().setUp()
        self.begin()

    def open(self, send=None):
        if self.w is not None:
            self.w.close()
            self.store.close()
            self.agents.close()
        self.store = ObjectStore(self.base / "world" / "app.db", natives())
        self.agents = ObjectStore(self.base / "world" / "agent.db", {})
        for store in (self.store, self.agents):
            self.addCleanup(store.close)
        self.w = self.world(attached={STORAGE: self.store}, top_level={AGENT_STORAGE: self.agents}, send=lambda number, value: self.sent.append(value))
        create_initial_objects(self.w, COMPONENTS, self.AGENT, [self.OWNER])

    def begin(self):
        self.w.begin()
        self.connect(PAPERS)
        self.call("/Agent", "make", ".", name="other", content={"programs": {"call": CALL}})
        self.sent.clear()

    def connect(self, place, participant=ADA, **more):
        self.external("terminal", CONNECT, participant=participant, content={
            "place": place, "title": "x", "system": "Linux", "shell": "/bin/sh", "instructions": None} | more)

    def call(self, by, program, path=T, **given):
        """The Agent, or an object that it created, calls a program."""
        obj = self.w.resolve(by)
        if path == ".":
            return execute(self.w, obj, program, given)
        return execute(self.w, obj, "call", {"path": path, "program": program, "with": given})

    def consent(self, kind, path=T, participant=None, **content):
        """A participant consents. Gives what others are told of it."""
        occurred = self.w.event_occurred(EXTERNAL_EVENT, self.value(kind, path, participant, **content))
        self.assertTrue(occurred.entered, occurred.reason)
        first = next(iter(self.w.executions(occurred.executions[0] - 1)))
        self.assertEqual((first.path, first.program, first.caller), ("/App", "receive", None))
        return first.result

    def value(self, kind, path=T, participant=None, **content):
        return exchanged((path.split("/") + [""])[2] or "App", kind, participant=participant or self.counting(path), object=path, content=content)

    def counting(self, path):
        return self.content(path)[CONSENTING][0]

    def denied(self, by, program, path=T, **given):
        """The call is refused, and nothing on the disk is another."""
        still = self.disk()
        with self.assertRaisesRegex(Refused, f"does not let '{by}' call '{program}'"):
            self.call(by, program, path, **given)
        self.assertEqual(self.disk(), still)

    def ask_first(self, *paths):
        """A participant has the Agent ask before it has commands executed there."""
        for path in paths or (T,):
            self.consent(WITHDRAW, path, program="execute")

    def commands(self, path=T):
        return [(one["command"], one["state"]) for one in self.content(path)["commands"]]


class WhoCountsTests(ConsentCase):
    def test_whose_consent_counts_at_first(self):
        for component in COMPONENTS:
            self.assertEqual(self.content(f"/App/{component.name}")[CONSENTING], [self.OWNER])
            self.assertTrue(component.open)
        self.connect(FAR, BO)
        self.assertEqual((self.content(P)[CONSENTING], self.content(F)[CONSENTING]), ([ADA], [BO]))

    def test_no_object_consents_for_a_participant(self):
        self.call("/Agent", REQUEST, command="ls")
        given = {"participant": self.OWNER, "content": {"request": 1}}
        for path in (*(f"/App/{component.name}" for component in COMPONENTS), P):
            for by in ("/Agent", "/other"):
                self.denied(by, PERMIT, path, kind=ALLOW, participant=self.OWNER, content={"program": "read", "anyone": True})
                self.denied(by, "receive", path, **self.value(ALLOW, path, program="read"))
        for by in ("/Agent", "/other"):
            for path in (T, P):
                self.denied(by, CONSENT, path, kind=ALLOW_ONCE, **given)
        self.assertEqual(self.sent, [])

    def test_only_those_count_that_the_object_names(self):
        self.ask_first()
        self.call("/Agent", REQUEST, command="ls")
        self.call("/Agent", REQUEST, command="ls -l")
        asked = {ALLOW: {"program": "execute"}, WITHDRAW: {"program": "read"}, ALLOW_ONCE: {"request": 1}, REFUSE: {"request": 2},
                 CONSENTING: {"add": [BO]}}
        for participant in (BO, {"platform": "harness", "account": "Agent"}, ADA):
            for kind, content in asked.items():
                with self.subTest(kind, participant=participant):
                    self.refused(self.value(kind, participant=participant, **content))
        for kind in set(CONSENTS) - set(asked):  # no object takes these yet
            self.refused(self.value(kind, program="read"))
        self.refused(exchanged("terminal", ALLOW, content={"program": "execute"}))  # of nobody
        self.assertEqual(self.consent(CONSENTING, add=[BO]), {"kind": CONSENTING, "object": T, "participant": self.OWNER, "component": "terminal"})
        self.assertEqual(self.content(P)[CONSENTING], [ADA])
        for kind, content in asked.items():  # the same events of the same participant
            self.consent(kind, participant=BO, **content)
        self.assertEqual((len(self.sent), self.w._permissions(self.w.resolve(T))["execute"][self.w.resolve("/Agent").id]), (1, True))
        self.consent(CONSENTING, participant=BO, remove=[self.OWNER])
        self.refused(self.value(ALLOW, participant=self.OWNER, program="read"))
        self.refused(self.value(CONSENTING, participant=BO, remove=[BO]))  # nobody could ever consent again
        self.assertIsNone(self.consent(CONSENTING, participant=BO, add=[BO]))

    def test_the_agent_and_what_it_contains_take_no_consent(self):
        for path in ("/Agent", "/Agent/memory", "/other", "/", "/App", "/App/chat", "/none", f"{T}/none"):
            for component in ("terminal", "Agent"):
                with self.subTest(path, component=component):
                    self.refused(exchanged(component, WITHDRAW, participant=self.OWNER, object=path, content={"program": "call"}))


class OtherOwnerTests(WhoCountsTests):
    """The same with another account: which one it is is nowhere in the code."""

    OWNER = {"platform": "telegram", "account": "7"}


class PermissionTests(ConsentCase):
    def may(self, path, program):
        """Whether the Agent and an object that it created may call a program, without its being executed."""
        found = []
        for by in ("/Agent", "/other"):
            try:
                self.call(by, program, path, **{"no such argument": 1})
                found.append(True)
            except Refused:
                found.append(False)
            except WorldError:
                found.append(True)
        return tuple(found)

    def test_every_program_for_others_can_be_disallowed_and_allowed(self):
        for path, open in (*((f"/App/{component.name}", component.open) for component in COMPONENTS), (P, ("execute", "read", "describe"))):
            for program in open:
                with self.subTest(path, program=program):
                    at_first = program not in ("admit", "read_request")  # who comes in is for participants to say until they let the Agent
                    self.assertEqual(self.may(path, program), (at_first, at_first and program != "execute"))
                    if not at_first:
                        self.consent(ALLOW, path, program=program)
                    told = {"kind": ALLOW, "object": path, "program": program, "participant": self.counting(path), "component": path.split("/")[2]}
                    self.assertIsNone(self.consent(ALLOW, path, program=program))  # it may at first
                    self.assertEqual(self.consent(WITHDRAW, path, program=program), told | {"kind": WITHDRAW})
                    self.assertEqual(self.may(path, program), (False, False))
                    self.assertIsNone(self.consent(WITHDRAW, path, program=program))
                    self.assertEqual(self.consent(ALLOW, path, program=program), told)
                    self.assertEqual(self.may(path, program), (True, False))
                    self.consent(ALLOW, path, program=program, anyone=True)
                    self.assertEqual(self.may(path, program), (True, True))
                    self.assertIsNone(self.consent(ALLOW, path, program=program))  # it may already
        self.assertEqual(self.sent, [])

    def test_what_is_not_for_a_participant_to_say(self):
        for program in (PERMIT, CONSENT, REQUEST, "receive", "none", None):
            for kind in (ALLOW, WITHDRAW):
                self.refused(self.value(kind, program=program))
        self.refused(self.value(ALLOW, "/App/tasks", program="start"))
        for content in ({}, {"program": "read", "anyone": 1}, {"program": "read", "more": 1}):
            self.refused(self.value(ALLOW, **content))

    def test_what_participants_do_goes_on_when_the_agent_may_not(self):
        """The object itself, and what contains it, still have the programs that they use."""
        for path, program in ((P, "describe"), ("/App/tasks", "create"), ("/App/calendar", "create"), ("/App/chat", "accounts")):
            self.consent(WITHDRAW, path, program=program)
        self.assertEqual(len(self.call("/Agent", "read")["workspaces"]), 1)
        self.external("tasks", "create", participant=ADA, content={"text": "water the plants"})
        self.external("calendar", "create", participant=ADA, content={"text": "tea", "time": 9000})


class DefaultTests(ConsentCase):
    """Nobody has decided anything yet."""

    def test_the_agent_has_a_command_executed_without_a_request(self):
        kept = {"place": {"folder": "/kept"}, "title": "x", "creator": ADA, "time": 1, "state": "connected", "since": 1, "system": "Linux", "shell": "/bin/sh",
                "instructions": None, "instructions_time": 1, "last": 0, "commands": []}
        self.external("terminal", KEPT, content=kept)  # as of a world that was put aside
        for path in (T, P, f"{T}/{workspace_name(kept['place'])}"):
            with self.subTest(path):
                self.sent.clear()
                self.assertEqual(self.call("/Agent", "execute", path, command="ls"), 1)
                self.assertEqual(([value["object"] for value in self.sent], self.commands(path), self.content(path)["requests"]), ([path], [("ls", "started")], []))
                self.denied("/other", "execute", path, command="ls")

    def test_a_participant_has_it_ask_first_and_not_any_more(self):
        for path in (T, P):
            with self.subTest(path):
                self.sent.clear()
                self.ask_first(path)
                self.denied("/Agent", "execute", path, command="one")
                self.assertEqual((self.call("/Agent", REQUEST, path, command="one"), self.commands(path), self.sent), (1, [], []))
                self.consent(ALLOW_ONCE, path, request=1)
                self.assertEqual(self.commands(path), [("one", "started")])
                self.open()  # it stays so
                self.denied("/Agent", "execute", path, command="two")
                self.consent(ALLOW, path, program="execute")
                self.assertEqual(self.call("/Agent", "execute", path, command="two"), 2)
                self.assertEqual([one["number"] for one in self.content(path)["requests"]], [1])


class CommandTests(ConsentCase):
    """The Agent is to ask first."""

    def setUp(self):
        super().setUp()
        self.ask_first(T, P)

    def test_a_command_is_refused_until_a_participant_allows_it(self):
        for path in (T, P):
            for by in ("/Agent", "/other"):
                self.denied(by, "execute", path, command="ls")
            self.assertEqual(self.sent, [])
            self.consent(ALLOW, path, program="execute")
            self.assertEqual(self.call("/Agent", "execute", path, command="ls"), 1)
            self.denied("/other", "execute", path, command="ls")
            self.consent(WITHDRAW, path, program="execute")
            self.denied("/Agent", "execute", path, command="ls")
            self.assertEqual([value["object"] for value in self.sent], [path])
            self.external("terminal", ENDED, object=path, content={"number": 1, "exit_code": 0, "output": ""})  # what had begun goes on
            self.sent.clear()

    def test_a_request_is_done_once_and_no_other(self):
        self.world_clock.now = 5
        for number, command in enumerate(("one", "two"), 1):
            self.assertEqual(self.call("/Agent", REQUEST, command=command, seconds=9), number)
        by = {"id": self.w.resolve("/Agent").id, "path": "/Agent"}
        waits = {"number": 2, "program": "execute", "arguments": {"command": "two", "seconds": 9}, "where": {"here": True, "folder": None}, "by": by, "from": "/",
                 "time": 5, "state": "waiting"}
        self.assertEqual((self.call("/Agent", "read", request=2), self.sent, self.commands()), (waits, [], []))
        self.open()
        self.world_clock.now = 10 ** 9  # however long it is
        event = self.value(ALLOW_ONCE, request=2) | {"id": "e1"}
        for _ in range(2):
            self.assertTrue(self.w.event_occurred(EXTERNAL_EVENT, event).entered)
            self.assertEqual([value["content"] for value in self.sent], [{"number": 1, "command": "two", "seconds": 9}])
        self.assertEqual(self.call("/Agent", "read", request=2),
                         waits | {"state": "allowed", "answered_by": self.OWNER, "answered": 10 ** 9, "result": 1})
        self.assertEqual((self.call("/Agent", "read", request=1)["state"], self.commands()), ("waiting", [("two", "started")]))
        self.denied("/Agent", "execute", command="two")
        self.refused(self.value(REFUSE, request=2))
        self.assertEqual([one.caller for one in self.w.executions(program="execute")], [self.w.resolve(T)])

    def test_one_request_is_allowed_with_all_that_come(self):
        for command in ("one", "two"):
            self.call("/Agent", REQUEST, command=command)
        chosen = self.value(ALLOW, program="execute", request=1) | {"id": "e1"}
        told = {"kind": ALLOW, "object": T, "program": "execute", "request": 1, "read": {"request": 1}, "result": 1, "participant": self.OWNER, "component": "terminal"}
        first, again = [self.w.event_occurred(EXTERNAL_EVENT, chosen) for _ in range(2)]
        for occurred in (first, again):  # the same event comes twice
            self.assertTrue(occurred.entered)
            self.assertEqual((self.commands(), self.may_execute()), ([("one", "started")], True))
        self.assertEqual(next(iter(self.w.executions(first.executions[0] - 1))).result, told)
        self.assertEqual([self.call("/Agent", "read", request=number)["state"] for number in (1, 2)], ["allowed", "waiting"])
        self.assertIsNone(self.consent(ALLOW, program="execute", request=1))  # another event for the same: nothing is left to do
        self.assertIsNone(self.consent(ALLOW, program="execute"))  # and one for none answers none
        self.assertEqual(self.commands(), [("one", "started")])
        self.assertEqual(self.consent(ALLOW, program="execute", request=2), told | {"request": 2, "read": {"request": 2}, "result": 2})  # though it is allowed already
        self.assertEqual(self.commands(), [("one", "started"), ("two", "started")])

    def test_one_that_was_allowed_already_changes_only_the_permission(self):
        self.call("/Agent", REQUEST, command="one")
        self.consent(ALLOW_ONCE, request=1)
        self.assertEqual(self.consent(ALLOW, program="execute", request=1), {"kind": ALLOW, "object": T, "program": "execute", "participant": self.OWNER, "component": "terminal"})
        self.assertEqual((self.commands(), self.may_execute()), ([("one", "started")], True))

    def test_if_the_request_cannot_be_done_nothing_is_allowed(self):
        for path, command in ((T, "no"), (P, "there")):
            self.call("/Agent", REQUEST, path, command=command)
        self.consent(REFUSE, request=1)
        self.external("terminal", "disconnect", participant=BO, object=P)
        for path, content, why in ((T, {"request": 1}, "it is refused"), (P, {"request": 1}, "is disconnected"), (T, {"request": 9}, "has no request 9"),
                                   (T, {"request": None}, "has no request None"), (T, {"request": 1, "program": "read"}, "refused")):
            still = self.content(path)
            occurred = self.w.event_occurred(EXTERNAL_EVENT, self.value(ALLOW, path, **{"program": "execute"} | content))
            self.assertEqual((occurred.entered, self.content(path)), (False, still))
            self.assertIn(why, occurred.reason)
        self.refused(self.value(WITHDRAW, program="execute", request=1))
        self.assertEqual((self.may_execute(), self.may_execute(P), self.sent), (False, False, []))
        self.call("/Agent", REQUEST, command="yes")
        self.refused(self.value(ALLOW, program="read", request=2))  # it is for another program

    def may_execute(self, path=T):
        return self.w._permissions(self.w.resolve(path))["execute"].get(self.w.resolve("/Agent").id, False)

    def test_a_request_that_is_refused(self):
        self.call("/Agent", REQUEST, command="ls")
        self.assertEqual(self.consent(REFUSE, request=1), {"kind": REFUSE, "object": T, "request": 1, "read": {"request": 1}, "participant": self.OWNER, "component": "terminal"})
        self.assertEqual((self.call("/Agent", "read", request=1)["state"], self.sent), ("refused", []))
        self.refused(self.value(ALLOW_ONCE, request=1))
        for wrong in ({"request": 2}, {"request": True}, {"request": "1"}, {}, {"request": 1, "command": "rm"}):
            self.refused(self.value(ALLOW_ONCE, **wrong))

    def test_what_cannot_be_executed_cannot_be_requested(self):
        for given in ({}, {"command": " "}, {"command": "ls", "seconds": 0}, {"command": "ls", "folder": "/"}):
            still = self.disk()
            with self.assertRaises(WorldError):
                self.call("/Agent", REQUEST, **given)
            self.assertEqual(self.disk(), still)

    def test_a_request_that_waits_stays_however_many_there_are(self):
        self.call("/Agent", REQUEST, command="first")
        for number in range(2, ANSWERED + 12):
            self.call("/Agent", REQUEST, command=str(number))
            self.consent(REFUSE, request=number)
        self.call("/Agent", REQUEST, command="last")
        kept = [one["number"] for one in self.content(T)["requests"]]
        self.assertEqual(kept, [1, *range(12, ANSWERED + 13)])
        self.assertEqual(len(self.call("/Agent", "read")["requests"]), 20)
        self.consent(ALLOW_ONCE, request=1)
        self.assertEqual(self.commands(), [("first", "started")])

    def test_one_that_can_no_longer_be_executed_waits_on(self):
        self.call("/Agent", REQUEST, P, command="ls")
        self.external("terminal", "disconnect", participant=BO, object=P)
        self.refused(self.value(ALLOW_ONCE, P, request=1))
        self.assertEqual(self.call("/Agent", "read", P, request=1)["state"], "waiting")
        self.connect(PAPERS)
        self.consent(ALLOW_ONCE, P, request=1)
        self.assertEqual(self.sent[-1]["content"], {"number": 1, "command": "ls", "seconds": 120, "place": PAPERS})

    def test_a_request_says_where(self):
        self.connect(FAR, OWNER)
        own = {"ssh": {"target": "ada@localhost", "folder": "/home/ada"}}
        self.connect(own, OWNER, here=True)
        there = {"folder": "/home/ada", "machine": "ada@far", "port": 22}
        for path, where in ((T, {"here": True, "folder": None}), (P, {"here": True, "folder": "/papers"}), (F, {"here": False} | there),
                            (f"{T}/{workspace_name(own)}", {"here": True, "folder": "/home/ada", "machine": "ada@localhost"})):
            self.call("/Agent", REQUEST, path, command="ls")
            self.assertEqual(self.call("/Agent", "read", path, request=1)["where"], where)

    def test_the_agent_is_told_how_an_object_lets_only_itself_call_a_program(self):
        self.assertIn('"." for the object itself', CREATE.parameters["content"]["about"])
        own = {"programs": {"in": source("return 7"), "go": source("return me.call(me.path(), 'in')")}, "permissions": {"in": {"*": False, ".": True}, "go": {"*": True}}}
        self.call("/Agent", "make", ".", name="tool", content=own)
        self.assertEqual(self.call("/Agent", "go", "/tool"), 7)
        self.denied("/Agent", "in", "/tool")

    def test_what_the_agent_does_itself_needs_no_consent(self):
        self.call("/Agent", "make", ".", name="tool", content={"programs": {"go": source("return 7")}})
        self.assertEqual(self.call("/Agent", "go", "/tool"), 7)
        self.call("/Agent", "make", ".", name="shut", content={"programs": {"go": source("return 7")}, "permissions": {"go": {"*": False}}})
        self.denied("/Agent", "go", "/shut")


class DecidedTests(ConsentCase):
    def test_no_participant_brings_what_was_decided_in_an_earlier_world(self):
        content = {CONSENTING: [BO], "programs": {"execute": "anyone"}, "requests": [], "last_request": 0}
        for path in (T, P):
            for participant in (self.OWNER, ADA):
                self.refused(exchanged("terminal", DECIDED, participant=participant, object=path, content=content))
            self.external("terminal", DECIDED, object=path, content=content)
            self.assertEqual((self.content(path)[CONSENTING], self.content(path)["permissions"]["execute"]), ([BO], {"*": True}))


    def test_what_a_model_asked_in_an_earlier_world_waits_no_more(self):
        asked = {"number": 3, "program": "model_asks", "arguments": {"command": "x", "kind": "execute", "paths": []}, "options": [], "wake": 9, "state": "waiting"}
        requested = {"number": 4, "program": "execute", "arguments": {"command": "x"}, "state": "waiting"}
        self.external("terminal", DECIDED, object=T, content={CONSENTING: [BO], "programs": {}, "requests": [asked, requested], "last_request": 4})
        self.assertEqual([(one["number"], one["state"]) for one in self.content(T)["requests"]], [(3, "cancelled"), (4, "waiting")])


class RenewedTests(ConsentCase):
    def test_a_terminal_that_lacks_only_what_is_for_the_tools_of_a_model(self):
        lacks = {"model_did", "model_asks", "model_asks_no_more"}
        self.consent(ALLOW, program="execute")
        for path in (T, P):
            own = self.content(path)
            with self.w._changing():
                self.w._change(self.w.resolve(path), own | {part: {name: value for name, value in own[part].items() if name not in lacks} for part in ("programs", "permissions")})
        before = {path: self.content(path) for path in (T, P)}
        self.external("terminal", RENEWED, content={"consenting": [BO], "here": []})
        for path, own in before.items():
            now = self.content(path)
            self.assertEqual(set(now["programs"]) - set(own["programs"]), lacks)
            self.assertEqual({name: now["permissions"][name] for name in own["permissions"]}, own["permissions"])  # what was decided stays
            self.assertEqual({name: value for name, value in now.items() if name not in ("programs", "permissions")},
                             {name: value for name, value in own.items() if name not in ("programs", "permissions")})

    def test_no_participant_renews_and_a_new_object_has_all_already(self):
        self.refused(exchanged("terminal", RENEWED, participant=self.OWNER, content={"consenting": [BO]}))
        still = {component.name: self.content(f"/App/{component.name}") for component in COMPONENTS}
        for name, own in still.items():
            self.external(name, RENEWED, content={"consenting": [BO]})
            self.assertEqual(self.content(f"/App/{name}"), own)
        with self.assertRaises(NoSuchProgram):
            self.call("/Agent", RENEWED)


del AppCase  # no tests


if __name__ == "__main__":
    unittest.main()
