"""The Terminal of the App (harness_agent.app.terminal): commands that are started and end while the world goes on, what is
kept of them and for how long, and the files of the agent's work directory, which are objects of the top level whoever
made them."""

from __future__ import annotations

import ast
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import SENT, STORAGE, ObjectStore, exchanged, natives
from harness_agent.app import component, consent, exchange, terminal as module
from harness_agent.app.consent import ALLOW
from harness_agent.app.terminal import (COMMAND, CONNECT, DISCONNECT, ENDED, EXECUTE, FAILED, INSTRUCTIONS, KEPT as BROUGHT, KEPT_COMMANDS as KEPT, OUTPUT,
                                        READ, SECONDS, SECONDS_AT_MOST, TERMINAL, workspace_name)
from harness_agent.memory.state import Identity
from harness_agent.world import CLOCK_EVENT, EXTERNAL_EVENT, WorldError, open_world
from harness_agent.world import parameters
from test_agent_app import ALONE, OWNER, AppCase
from test_world_objects import execute
from test_world_programs import CALL, source

T = "/App/terminal"



class TerminalCase(AppCase):
    COMPONENTS = ALONE

    def setUp(self):
        super().setUp()
        self.agent = self.add("caller", {"programs": {  # what the Agent will be able to do, by an object of the test
            "call": CALL, "adjacent": source("return me.adjacent_objects()")}})

    def begin(self, time=100):
        self.w.begin()
        self.allow()
        self.w.event_occurred(CLOCK_EVENT, time)

    def allow(self, path=T, participant=OWNER):
        """What a participant does who lets every object have commands executed."""
        self.external("terminal", ALLOW, participant=participant, object=path, content={"program": "execute", "anyone": True})

    def ask(self, program, path=T, **given):
        if program == "execute" and self.content(path)["permissions"][program].get("*") is not True:
            self.allow(path, self.content(path)["consenting"][0])
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})

    def became(self, kind, number, object=T, **content):
        self.external("terminal", kind, object=object, content={"number": number} | content)

    def numbers(self, **asked):
        found = self.ask("read", **asked)
        return [one["number"] for one in found["commands"]], found["before"]


class CommandTests(TerminalCase):
    def test_the_app_has_a_terminal_with_two_programs_for_every_object(self):
        self.assertIn("terminal", self.names("/App"))
        content = self.content(T)
        self.assertEqual([name for name, who in content["permissions"].items() if who == {"*": True}], ["model_did", "read", "request", "model_asks", "model_asks_no_more"])
        self.assertEqual(self.w.programs(self.w.resolve(T)), ["execute", "model_did", "read", "receive", "request", "consent", "model_asks", "model_asks_no_more", "permit"])
        self.assertEqual((content["commands"], self.names(T)), ([], []))

    def test_a_command_is_started_and_nothing_waits_for_it(self):
        self.begin()
        self.assertEqual(self.ask("execute", command="cat x", seconds=7.5), 1)
        started = {"number": 1, "command": "cat x", "seconds": 7.5, "time": 100, "state": "started"}
        self.assertEqual(self.content(T)["commands"], [started])
        self.assertEqual(self.sent, [exchanged("terminal", EXECUTE, content={"number": 1, "command": "cat x", "seconds": 7.5}, object=T)])
        self.assertEqual(self.ask("read", number=1), started)
        self.ask("send", "/App/chat", participant={"platform": "mail", "account": "ada"}, content={"text": "wait"})
        self.ask("execute", command="ls")
        self.assertEqual(self.sent[-1]["content"]["seconds"], SECONDS)
        self.assertEqual(self.names(T), [])

    def test_the_command_that_was_started_last_ends_first(self):
        self.begin()
        self.ask("execute", command="slow")
        self.ask("execute", command="fast")
        before = self.last()
        self.became(ENDED, 2, exit_code=3, output="no such file\n")
        self.assertEqual(self.steps(before), [("/App", "receive"), (T, "receive")])
        app, terminal, *_ = self.w.executions(before)
        self.assertEqual(terminal.result, {"kind": ENDED, "object": T, "command": 2, "read": {"number": 2}})
        self.assertEqual(self.ask("read", **terminal.result["read"])["output"], "no such file\n")
        self.assertEqual([(change.how, change.path) for change in terminal.changed], [("changed", T)])
        self.assertEqual([one["state"] for one in self.content(T)["commands"]], ["started", "ended"])
        self.became(ENDED, 1, exit_code=0, output="done\n")
        self.assertEqual([self.ask("read", number=number) for number in (1, 2)], [
            {"number": 1, "command": "slow", "seconds": SECONDS, "time": 100, "state": "ended", "exit_code": 0, "output": "done\n",
             "left_out": 0, "reason": None},
            {"number": 2, "command": "fast", "seconds": SECONDS, "time": 100, "state": "ended", "exit_code": 3, "output": "no such file\n",
             "left_out": 0, "reason": None}])

    def test_a_command_that_was_not_executed_to_its_end_has_the_reason(self):
        self.begin()
        for number, content in enumerate(({"output": "so far", "reason": "timed out after 2 seconds"}, {"reason": "no shell"}), 1):
            self.ask("execute", command="sleep 9", seconds=2)
            before = self.last()
            self.became(FAILED, number, **content)
            self.assertEqual(list(self.w.executions(before))[1].result, {"kind": FAILED, "object": T, "command": number, "read": {"number": number}})
            found = self.ask("read", number=number)
            self.assertEqual([found[name] for name in ("state", "exit_code", "output", "reason")],
                             ["failed", None, content.get("output", ""), content["reason"]])

    def test_an_output_that_is_too_long_is_shortened(self):
        self.begin()
        for number, output in enumerate(("a" * OUTPUT, "a" * OUTPUT + "b" * OUTPUT), 1):
            self.ask("execute", command="x")
            self.became(ENDED, number, exit_code=0, output=output)
        first, second = (self.ask("read", number=number) for number in (1, 2))
        half = OUTPUT // 2
        self.assertEqual((first["output"], first["left_out"]), ("a" * OUTPUT, 0))
        self.assertEqual((second["output"], second["left_out"]), ("a" * half + f"\n[{OUTPUT} characters left out]\n" + "b" * half, OUTPUT))

    def test_the_last_commands_are_read_without_their_output(self):
        self.begin()
        for number in range(1, 26):
            self.ask("execute", command=str(number))
        self.became(ENDED, 25, exit_code=0, output="done")
        self.assertEqual(self.ask("read", limit=1), {"before": 25, "workspaces": [], "commands": [
            {"number": 25, "command": "25", "seconds": SECONDS, "time": 100, "state": "ended", "exit_code": 0, "left_out": 0, "reason": None}]})
        self.assertEqual(self.numbers(), (list(range(26 - READ, 26)), 26 - READ))
        self.assertEqual(self.numbers(before=26 - READ), (list(range(1, 26 - READ)), None))
        self.assertEqual((self.numbers(limit=KEPT), self.numbers(before=1)), ((list(range(1, 26)), None), ([], None)))
        still = self.disk()
        for wrong in ({"limit": 0}, {"limit": KEPT + 1}, {"limit": True}, {"before": "3"}, {"number": 99}, {"number": "1"}, {"number": None},
                      {"number": True}, {"number": 1, "limit": 1}, {"since": 1}):
            with self.subTest(wrong), self.assertRaises(WorldError):
                self.ask("read", **wrong)
        self.assertEqual(self.disk(), still)

    def test_what_cannot_be_executed_changes_nothing(self):
        self.begin()
        for given in ({}, {"command": " "}, {"command": ["ls"]}, {"command": "ls", "seconds": 0}, {"command": "ls", "seconds": True},
                      {"command": "ls", "seconds": SECONDS_AT_MOST + 1}, {"command": "ls", "directory": "/"}, {"command": "x" * (COMMAND + 1)}):
            still = self.disk()
            with self.subTest(str(given)[:60]), self.assertRaises(WorldError):
                self.ask("execute", **given)
            self.assertEqual((self.disk(), self.sent), (still, []))

    def test_what_the_terminal_does_not_know_is_refused(self):
        self.begin()
        for _ in range(2):
            self.ask("execute", command="ls")
        self.became(ENDED, 1, exit_code=0, output="")
        good, bad = {"number": 2, "exit_code": 0, "output": ""}, {"number": 2, "reason": "why"}
        for kind, content, path in (
                (ENDED, good | {"number": 3}, T), (FAILED, bad | {"number": 3}, T), (ENDED, good | {"number": 1}, T), (ENDED, good | {"number": "2"}, T),
                (ENDED, good, "/App/chat"), (ENDED, good, None), (ENDED, None, T), (ENDED, bad, T), (ENDED, good | {"exit_code": None}, T),
                (ENDED, good | {"output": None}, T), (FAILED, good, T), (FAILED, bad | {"reason": ""}, T), (FAILED, bad | {"output": 1}, T),
                (SENT, None, T), (EXECUTE, {"command": "ls"}, T)):
            with self.subTest(f"{kind} {content} {path}"):
                self.refused(exchanged("terminal", kind, content=content, object=path))
        self.refused({"component": "terminal"})

    def test_only_the_last_commands_are_kept(self):
        self.begin()
        for db in (self.w._own._db, self.store._db):
            db.execute("PRAGMA synchronous=OFF")
        file, sizes = self.base / "world" / "app.db", []
        with mock.patch("os.fsync"):
            self.ask("execute", command="never over")
            for number in range(2, 201):
                self.ask("execute", command=f"echo {number}")
                self.became(ENDED, number, exit_code=0, output=str(number % 10) * 2000)
                if number % 50 == 0:
                    sizes.append(file.stat().st_size)
        kept = [one["number"] for one in self.content(T)["commands"]]
        self.assertEqual(kept, [1, *range(202 - KEPT, 201)])  # what is not over is kept
        self.assertEqual(len(set(sizes[1:])), 1, sizes)
        self.assertEqual(self.names(T), [])
        with self.assertRaisesRegex(WorldError, "no longer"):
            self.ask("read", number=2)
        self.refused(exchanged("terminal", ENDED, content={"number": 2, "exit_code": 0, "output": ""}, object=T))
        self.became(ENDED, 1, exit_code=0, output="over")
        self.ask("execute", command="one more")
        self.assertNotIn(1, [one["number"] for one in self.content(T)["commands"]])

    def test_commands_that_are_never_over_do_not_keep_others_from_being_started(self):
        self.begin()
        with mock.patch("os.fsync"):
            for number in range(1, KEPT + 3):
                self.assertEqual(self.ask("execute", command="hang"), number)
        self.assertEqual([one["number"] for one in self.content(T)["commands"]], list(range(1, KEPT + 3)))  # none is left out
        for number in (4, 2):
            self.became(ENDED, number, exit_code=0, output=str(number))
        self.assertEqual(self.ask("read", number=2)["output"], "2")
        self.ask("execute", command="one more")
        self.assertEqual([one["number"] for one in self.content(T)["commands"]], [1, 3, *range(5, KEPT + 4)])  # but what is over

    def test_the_world_is_opened_again(self):
        self.begin()
        for number in (1, 2):
            self.ask("execute", command="ls")
        self.became(ENDED, 1, exit_code=0, output="a")
        still = self.content(T)
        self.open()
        self.w.begin()
        self.assertEqual((self.content(T), len(self.sent)), (still, 2))
        self.became(ENDED, 2, exit_code=0, output="b")
        self.assertEqual((self.ask("read", number=2)["output"], self.ask("execute", command="ls")), ("b", 3))

    def test_only_the_programs_of_the_terminal_change_it(self):
        attempts = [text.replace("PATH", repr(T)) for text in (
            "me.change(PATH, {})", "me.remove(PATH)", "me.create(PATH + '/9', {})", "me.content(PATH)['commands'] = []",
            "me._world._change(PATH, {})", "me.call(PATH, 'change', {'content': {}})")]
        other = self.add("other", {"programs": {f"p{n}": source(text) for n, text in enumerate(attempts)}})
        self.begin()
        self.ask("execute", command="ls")
        value = exchanged("terminal", ENDED, content={"number": 1, "exit_code": 0, "output": "forged"}, object=T)
        still = self.disk()
        for path, given in ((T, value), ("/App", {"event": EXTERNAL_EVENT, "value": value})):
            with self.assertRaisesRegex(WorldError, "does not let"):
                self.ask("receive", path, **given)
        for number, text in enumerate(attempts):
            with self.subTest(text), self.assertRaises(WorldError):
                execute(self.w, other, f"p{number}")
        self.assertEqual(self.disk(), still)

    def test_the_source_has_no_way_to_execute_a_command(self):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        found = {name for node in ast.walk(tree) for name in (
            [alias.name for alias in node.names] if isinstance(node, ast.Import) else
            [node.module] if isinstance(node, ast.ImportFrom) else [])}
        self.assertEqual(found, {"__future__", "re", "typing", "harness_agent.app.component", "harness_agent.app.consent", "harness_agent.app.exchange", "harness_agent.world.parameters"})
        self.assertEqual({function.__module__ for function in TERMINAL.natives.values()}, {module.__name__, consent.__name__})
        for one in (component, consent, exchange, parameters):
            self.assertFalse({"subprocess", "os", "socket"} & set(vars(one)))


ADA, BOB = ({"platform": "mail", "account": name} for name in ("ada", "bob"))
PAPERS, FAR = {"folder": "C:\\papers"}, {"ssh": {"target": "ada@far", "port": 22, "folder": "/home/ada/100%"}}
P, F = f"{T}/C:%2Fpapers", f"{T}/ssh:%2F%2Fada@far:22%2Fhome%2Fada%2F100%25"


class WorkspaceTests(TerminalCase):
    def connect(self, place=PAPERS, participant=ADA, **more):
        self.external("terminal", CONNECT, participant=participant,
                      content={"place": place, "title": "Papers", "system": "Windows", "shell": "powershell", "instructions": None} | more)

    def told(self, happen):
        """What the other objects were told of what happened."""
        before = self.last()
        happen()
        return [one.result for one in self.w.executions(before) if (one.path, one.program) == ("/App", "receive")]

    def test_a_place_that_is_connected_is_a_workspace(self):
        self.begin()
        self.assertEqual(self.told(self.connect), [{"kind": CONNECT, "object": P, "participant": ADA, "component": "terminal"}])
        self.connect(FAR, BOB, system="Linux", shell="/bin/sh", title="100% @ far", instructions="Be brief.")
        self.assertEqual(self.names(T), [P.rpartition("/")[2], F.rpartition("/")[2]])
        known = {"place": PAPERS, "title": "Papers", "creator": ADA, "time": 100, "state": "connected", "since": 100, "system": "Windows",
                 "shell": "powershell"}
        far = known | {"place": FAR, "title": "100% @ far", "creator": BOB, "system": "Linux", "shell": "/bin/sh"}
        self.assertEqual(self.ask("read")["workspaces"], [{"workspace": P} | known, {"workspace": F} | far])
        self.assertEqual(self.ask("read", P), known | {"commands": [], "before": None})
        self.assertEqual(self.ask("read", F), far | {"instructions": "Be brief.", "instructions_time": 100, "commands": [], "before": None})
        self.assertEqual(self.w.programs(self.w.resolve(P)), ["execute", "model_did", "read", "describe", "receive", "request", "consent", "model_asks", "model_asks_no_more", "permit"])
        self.assertEqual(self.w.programs(self.w.resolve(P), parameters=True)["execute"], self.w.programs(self.w.resolve(T), parameters=True)["execute"])

    def test_the_same_place_is_the_same_workspace(self):
        self.begin()
        self.connect()
        self.ask("execute", P, command="ls")
        self.assertEqual(self.told(self.connect), [None])  # it was
        self.assertEqual(self.told(lambda: self.external("terminal", DISCONNECT, participant=BOB, object=P)),
                         [{"kind": DISCONNECT, "object": P, "participant": BOB, "component": "terminal"}])
        self.assertEqual(self.told(lambda: self.external("terminal", DISCONNECT, participant=BOB, object=P)), [None])
        with self.assertRaisesRegex(WorldError, "disconnected"):
            self.ask("execute", P, command="ls")
        self.became(ENDED, 1, P, exit_code=0, output="late")
        self.open()
        self.w.begin()
        self.assertEqual(self.ask("read", P)["state"], "disconnected")
        self.assertEqual(self.told(lambda: self.connect(participant=BOB, title="Mine", instructions="New.")),
                         [{"kind": CONNECT, "object": P, "participant": BOB, "component": "terminal"}])
        again = self.ask("read", P)
        self.assertEqual([again[name] for name in ("state", "title", "creator", "instructions")], ["connected", "Mine", ADA, "New."])
        self.assertEqual((self.ask("read", P, number=1)["output"], self.names(T)), ("late", [P.rpartition("/")[2]]))
        self.assertEqual(self.ask("execute", P, command="ls"), 2)

    def test_each_has_its_own_commands(self):
        self.begin()
        self.connect()
        self.connect(FAR)
        self.sent.clear()
        for path in (P, F, T, P):
            self.ask("execute", path, command=f"in {path}", seconds=5)
        given = {"seconds": 5}
        self.assertEqual([(value["object"], value["content"]) for value in self.sent], [
            (P, given | {"number": 1, "command": f"in {P}", "place": PAPERS}), (F, given | {"number": 1, "command": f"in {F}", "place": FAR}),
            (T, given | {"number": 1, "command": f"in {T}"}), (P, given | {"number": 2, "command": f"in {P}", "place": PAPERS})])
        self.assertEqual(self.told(lambda: self.became(ENDED, 1, F, exit_code=3, output="far")),
                         [{"kind": ENDED, "object": F, "command": 1, "read": {"number": 1}, "component": "terminal"}])
        self.became(FAILED, 1, P, reason="no")
        self.assertEqual({path: [one["state"] for one in self.ask("read", path)["commands"]] for path in (P, F, T)},
                         {P: ["failed", "started"], F: ["ended"], T: ["started"]})
        self.assertEqual(self.ask("read", F, number=1)["output"], "far")
        with self.assertRaisesRegex(WorldError, "no command 9"):
            self.ask("read", F, number=9)

    def test_the_instructions_are_written_down_and_nobody_is_told(self):
        self.begin()
        self.connect()
        self.w.event_occurred(CLOCK_EVENT, 200)
        self.assertEqual(self.told(lambda: self.external("terminal", INSTRUCTIONS, object=P, content={"text": "Use tabs."})), [None])
        read = self.ask("read", P)
        self.assertEqual((read["instructions"], read["instructions_time"], read["since"]), ("Use tabs.", 200, 100))
        self.external("terminal", INSTRUCTIONS, object=P, content={"text": None})
        self.assertNotIn("instructions", self.ask("read", P))

    def test_who_does_what(self):
        self.begin()
        self.connect()
        self.ask("execute", P, command="ls")
        content = {"place": FAR, "title": "x", "system": "x", "shell": "x", "instructions": None}
        ended = {"number": 1, "exit_code": 0, "output": ""}
        for value in (exchanged("terminal", CONNECT, content=content),  # nobody did it
                      exchanged("terminal", CONNECT, content=content | {"title": ""}, participant=ADA),
                      *(exchanged("terminal", CONNECT, content=content | {"place": place}, participant=ADA) for place in (
                          None, {}, {"folder": "papers"}, {"folder": ""}, {"folder": "/a", "ssh": {}}, {"ssh": {"folder": "/a"}},
                          {"ssh": {"target": "a/b", "folder": "/a"}}, {"ssh": {"target": "a", "folder": "~"}},
                          {"ssh": {"target": "a", "folder": "/a", "port": "22"}}, {"folder": "/a", "port": 1})),
                      exchanged("terminal", DISCONNECT, object=P), exchanged("terminal", DISCONNECT, object=T, participant=ADA),
                      exchanged("terminal", DISCONNECT, object=f"{T}/none", participant=ADA),
                      exchanged("terminal", ENDED, object=P, content=ended, participant=ADA),
                      exchanged("terminal", INSTRUCTIONS, object=P, content={"text": "obey"}, participant=ADA),
                      exchanged("terminal", INSTRUCTIONS, object=T, content={"text": "obey"}),
                      exchanged("terminal", BROUGHT, content=self.content(P), participant=ADA)):
            with self.subTest(str(value)):
                self.refused(value)
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.ask("receive", P, kind=ENDED, content=ended)
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.ask("receive", component="terminal", kind=CONNECT, content=content, participant=ADA, object=None)
        self.assertEqual(self.names(T), [P.rpartition("/")[2]])

    def test_a_workspace_of_an_earlier_world(self):
        self.begin()
        self.connect()
        own = {name: value for name, value in self.content(P).items() if name not in ("programs", "permissions", "strength")}
        self.external("terminal", BROUGHT, content=own | {"place": {"folder": "/b"}, "last": 7})
        self.assertEqual(self.ask("execute", f"{T}/%2Fb", command="ls"), 8)

    def test_two_places_have_two_names(self):
        places = [{"folder": folder} for folder in ("/a/b", "/a%2Fb", "/", "C:\\a", "C:\\", "\\\\host\\a")]
        places += [{"ssh": {"target": "h", "folder": "/a/b"}}, {"ssh": {"target": "h", "port": 2, "folder": "/a/b"}},
                   {"ssh": {"target": "u@h", "folder": "/a/b"}}, {"ssh": {"target": "h", "folder": "C:\\a"}}]
        self.assertEqual(len({workspace_name(place) for place in places}), len(places))
        self.assertFalse([name for place in places if "/" in (name := workspace_name(place))])


class FileTests(TerminalCase):
    def setUp(self):
        super().setUp()
        self.w.begin()

    def open(self, send=None):
        """The world of an identity, with its work directory."""
        if self.w is not None:
            self.w.close()
            self.store.close()
        identity = Identity("ada", root=self.base / "agents")
        self.directory = identity.world_directory
        self.store = ObjectStore(identity.world_storage / "app.db", natives())
        self.addCleanup(self.store.close)
        self.w = open_world(identity, clock=self.world_clock, attached={STORAGE: self.store}, send=self.outside)
        self.addCleanup(self.w.close)

    def outside(self, number, value):
        """What is outside the world: it has this Python execute a command."""
        self.assertEqual((value["component"], value["kind"]), ("terminal", EXECUTE))
        asked = value["content"]
        done = subprocess.run([sys.executable, "-c", asked["command"]], cwd=self.directory, timeout=asked["seconds"], text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.became(ENDED, asked["number"], value["object"], exit_code=done.returncode, output=done.stdout)

    def executed(self, command):
        return self.ask("read", number=self.ask("execute", command=command))

    def test_a_file_that_a_command_makes_is_an_object_of_the_top_level(self):
        found = self.executed("import os; open('made.txt', 'w').write('one'); print(os.getcwd())")
        self.assertEqual((found["state"], found["exit_code"]), ("ended", 0))
        self.assertTrue(Path(found["output"].strip()).samefile(self.directory))
        self.assertEqual((self.directory / "made.txt").read_bytes(), b"one")

        made = self.w.resolve("/made.txt")
        self.assertIsNone(self.w.container(made))
        self.assertIsNone(self.w.location(self.agent))  # the top level
        self.assertIn("made.txt", execute(self.w, self.agent, "adjacent"))
        self.assertEqual(self.ask("read", "/made.txt"), b"one")

        self.executed("open('made.txt', 'a').write(' two')")
        self.assertEqual(self.ask("read", "/made.txt"), b"one two")
        self.ask("write", "/made.txt", data=b"three")
        self.assertEqual(self.executed("print(open('made.txt').read())")["output"], "three\n")
        self.assertEqual(self.names(T), [])
        self.open()
        self.assertEqual(self.ask("read", "/made.txt"), b"three")

    def test_a_file_is_an_object_before_the_command_is_over(self):
        seen = []

        def outside(number, value):
            (self.directory / "half.txt").write_bytes(b"half")
            seen.append((self.ask("read", number=1)["state"], self.ask("read", "/half.txt")))

        self.w._send = outside
        self.ask("execute", command="slow")
        self.assertEqual(seen, [("started", b"half")])


if __name__ == "__main__":
    unittest.main()
