"""The Terminal of the App (harness_agent.app.terminal): commands in the agent's work directory, whose files are objects of the
top level whoever made them, and what is given and recorded of a command."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_agent.app import STORAGE, ObjectStore, exchanged, natives
from harness_agent.app.terminal import OUTPUT, SECONDS, SECONDS_AT_MOST, natives_with
from harness_agent.memory.state import Identity
from harness_agent.world import CLOCK_EVENT, WorldError, open_world
from test_agent_app import AppCase
from test_world_objects import execute
from test_world_programs import CALL, source


class TerminalCase(AppCase):
    def setUp(self):
        self.ran, self.gives = [], (0, "done\n")
        self.run_command = self.pretend
        super().setUp()
        self.agent = self.add("caller", {"programs": {  # what the Agent will be able to do, by an object of the test
            "call": CALL, "adjacent": source("return me.adjacent_objects()")}})

    def open(self, send=None):
        """The world of an identity, with its work directory."""
        if self.w is not None:
            self.w.close()
            self.store.close()
        identity = Identity("ada", root=self.base / "agents")
        self.directory = identity.workspace_dir()
        self.store = ObjectStore(identity.directory / "world" / "app.db",
                                 natives() | natives_with(self.run_command, self.directory))
        self.addCleanup(self.store.close)
        self.w = open_world(identity, attached={STORAGE: self.store}, send=lambda number, value: self.sent.append(value))
        self.addCleanup(self.w.close)

    def disk(self):
        return {str(file): file.read_bytes() if file.is_file() else None for file in sorted(self.base.rglob("*"))}

    def pretend(self, command, directory, seconds):
        self.ran.append((command, directory, seconds))
        if isinstance(self.gives, Exception):
            raise self.gives
        return self.gives

    def ask(self, program, path="/App/terminal", **given):
        return execute(self.w, self.agent, "call", {"path": path, "program": program, "with": given})


class CommandTests(TerminalCase):
    def test_the_app_has_a_terminal_with_one_program_for_every_object(self):
        self.assertIn("terminal", self.names("/App"))
        self.assertEqual(self.names("/App/terminal"), [])
        self.assertEqual(self.w.programs(self.w.resolve("/App/terminal")), ["execute"])
        self.assertEqual(self.content("/App/terminal")["permissions"], {"execute": {"*": True}})

    def test_a_command_is_executed_in_the_work_directory_and_recorded(self):
        self.w.begin()
        self.w.event_occurred(CLOCK_EVENT, 100)
        self.gives = 3, "no such file\n"
        found = self.ask("execute", command="cat x", seconds=7.5)
        self.assertEqual(found, {"exit_code": 3, "output": "no such file\n", "left_out": 0, "failed": None})
        self.ask("execute", command="ls")
        self.assertEqual(self.ran, [("cat x", str(self.directory), 7.5), ("ls", str(self.directory), SECONDS)])
        record, _ = self.w.executions(object=self.w.resolve("/App/terminal"))
        self.assertEqual((record.program, record.arguments, record.result, record.caller, record.time, record.changed),
                         ("execute", {"command": "cat x", "seconds": 7.5}, found, self.agent, 100, []))
        self.open()
        self.assertEqual([record.arguments["command"] for record in self.w.executions(program="execute")], ["cat x", "ls"])

    def test_an_output_that_is_too_long_is_shortened(self):
        self.w.begin()
        self.gives = 0, "a" * OUTPUT
        self.assertEqual((self.ask("execute", command="x")["output"], self.ask("execute", command="x")["left_out"]), ("a" * OUTPUT, 0))
        self.gives = 0, "a" * OUTPUT + "b" * OUTPUT
        found = self.ask("execute", command="x")
        half = OUTPUT // 2
        self.assertEqual(found["output"], "a" * half + f"\n[{OUTPUT} characters left out]\n" + "b" * half)
        self.assertEqual((found["left_out"], found["exit_code"]), (OUTPUT, 0))

    def test_a_command_that_was_not_executed_to_its_end_has_failed(self):
        self.w.begin()
        for gives, output, reason in (((None, "so far"), "so far", "timed out after 2 seconds"),
                                      (OSError("no shell"), "", "no shell"), (TimeoutError(), "", "TimeoutError")):
            self.gives = gives
            with self.subTest(reason):
                found = self.ask("execute", command="sleep 9", seconds=2)
                self.assertEqual(found, {"exit_code": None, "output": output, "left_out": 0, "failed": reason})
                self.assertEqual([record.result for record in self.w.executions(program="execute")][-1], found)

    def test_what_cannot_be_executed_changes_nothing(self):
        self.w.begin()
        for given in ({}, {"command": " "}, {"command": ["ls"]}, {"command": "ls", "seconds": 0}, {"command": "ls", "seconds": True},
                      {"command": "ls", "seconds": SECONDS_AT_MOST + 1}, {"command": "ls", "directory": "/"}):
            still = self.disk()
            with self.subTest(given), self.assertRaises(WorldError):
                self.ask("execute", **given)
            self.assertEqual(self.disk(), still)
        self.assertEqual(self.ran, [])
        self.run_command = None
        self.open()
        still = self.disk()
        with self.assertRaisesRegex(WorldError, "nothing to execute commands with"):
            self.ask("execute", command="ls")
        self.assertEqual(self.disk(), still)

    def test_no_external_event_is_for_the_terminal(self):
        self.w.begin()
        for value in (exchanged("terminal", "execute", content={"command": "ls"}), {"component": "terminal"}):
            self.refused(value)
        self.assertEqual(self.ran, [])


class FileTests(TerminalCase):
    def setUp(self):
        super().setUp()
        self.run_command = self.really
        self.open()
        self.w.begin()

    def really(self, command, directory, seconds):
        """Has this Python execute the command."""
        done = subprocess.run([sys.executable, "-c", command], cwd=directory, timeout=seconds, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return done.returncode, done.stdout

    def test_a_file_that_a_command_makes_is_an_object_of_the_top_level(self):
        found = self.ask("execute", command="import os; open('made.txt', 'w').write('one'); print(os.getcwd())")
        self.assertEqual((found["exit_code"], found["failed"]), (0, None))
        self.assertTrue(Path(found["output"].strip()).samefile(self.directory))
        self.assertEqual((self.directory / "made.txt").read_bytes(), b"one")

        made = self.w.resolve("/made.txt")
        self.assertIsNone(self.w.container(made))
        self.assertEqual(self.w.path(made), "/made.txt")
        self.assertIsNone(self.w.location(self.agent))  # the top level
        self.assertIn("made.txt", execute(self.w, self.agent, "adjacent"))
        self.assertEqual(self.ask("read", "/made.txt"), b"one")

        self.ask("execute", command="open('made.txt', 'a').write(' two')")
        self.assertEqual(self.ask("read", "/made.txt"), b"one two")
        self.ask("write", "/made.txt", data=b"three")
        self.assertEqual(self.ask("execute", command="print(open('made.txt').read())")["output"], "three\n")
        self.assertEqual(self.names("/App/terminal"), [])
        self.open()
        self.assertEqual(self.ask("read", "/made.txt"), b"three")

    def test_the_exit_code_and_the_errors_of_a_command_are_given(self):
        found = self.ask("execute", command="import sys; print('out'); sys.exit('wrong')")
        self.assertEqual(found["exit_code"], 1)
        self.assertEqual(sorted(found["output"].split()), ["out", "wrong"])


if __name__ == "__main__":
    unittest.main()
