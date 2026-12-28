"""The workspaces in the terminal chat and in the command line: what is typed names a place or one of them, a window has the messages about its
workspace and what was executed there, and `the-harness agent workspaces` does the same. The routes and the world are the real ones."""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_life_terminal as life_terminal  # first: it finds the packages
from test_life_world import until

from harness import workspaces
from harness.problems import Problem
from harness.tui import agent as life_view, views
from harness_agent import cli, frontends
from harness_agent.agent import Reply
from harness_agent.runtime.world_exchange import USER
from test_life_chat import on_host
from test_tui_agent import Following, Routes
from test_tui_recovery import chat as bare_chat
from test_world_agent_wake import cause_in
from world_entries import asked


class NameTests(unittest.TestCase):
    def test_what_is_typed_is_a_folder_or_a_machine(self):
        for typed, place in (("ada@far:~/papers", {"ssh": {"host": "ada@far", "folder": "~/papers"}}), ("far:", {"ssh": {"host": "far", "folder": "~"}}),
                             ("ssh://ada@far:22/srv", {"ssh": {"host": "ada@far", "port": 22, "folder": "/srv"}}), ("ssh://far", {"ssh": {"host": "far", "folder": "~"}})):
            with self.subTest(typed):
                self.assertEqual(workspaces.place_of(typed), place)
        self.assertEqual(workspaces.place_of("papers"), {"folder": str(Path("papers").resolve())})
        self.assertIn("folder", workspaces.place_of("C:\\papers"))
        with self.assertRaises(Problem):
            workspaces.place_of(" ")

    @unittest.skipIf(os.name == "nt", "Windows drops the blanks at the end of a folder's name")
    def test_a_folder_whose_name_ends_in_a_blank_is_not_its_sibling(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for name in ("papers", "papers ", "notes "):
                (root / name).mkdir()
            rows = [{"workspace": "/App/terminal/papers", "title": "papers", "place": {"folder": str(root / "papers")}}]
            self.assertEqual(workspaces.place_of(f"{root}/notes "), {"folder": f"{root}/notes "})
            self.assertEqual(workspaces.place_of(f" {root}/papers  "), {"folder": f"{root}/papers"})
            self.assertEqual(workspaces.find(rows, f"{root}/papers\n")["title"], "papers")
            for typed in (f"{root}/papers ", f"{root}/papers /."):
                with self.subTest(typed), self.assertRaises(Problem):
                    workspaces.find(rows, typed)

    def test_one_is_found_by_its_path_its_place_or_its_title(self):
        rows = [{"workspace": f"/App/terminal/{title}", "title": title, "place": place} for title, place in (
            ("papers", {"folder": str(Path("papers").resolve())}), ("papers @ far", {"ssh": {"target": "ada@far", "folder": "/srv/papers"}}), ("Old", {"folder": "/old"}))]
        for typed, title in (("papers", "papers"), ("/App/terminal/Old", "Old"), ("old", "Old"), ("far", "papers @ far"), ("ssh://ada@far/srv/papers", "papers @ far")):
            with self.subTest(typed):
                self.assertEqual(workspaces.find(rows, typed)["title"], title)
        for typed in ("pap", "none", ""):
            with self.subTest(typed), self.assertRaises(Problem):
                workspaces.find(rows, typed)


class FrontendCase(life_terminal.ConnectingTests.__base__):
    def setUp(self):
        super().setUp()
        self.path = self.connect(self.folder())["workspace"]
        self.settled(self.ada)

    def works(self):
        """The model has a command executed where the message is about, and says so there; then it says something about nothing."""
        steps = [asked(self.path, "execute", command="echo hi"),
                 asked("/App/chat", "send", participant=on_host(USER), content={"text": "done", "about": self.path}),
                 asked("/App/chat", "send", participant=on_host(USER), content={"text": "by the way"})]

        def answer(context, call, stopped):
            if "external event chat/message" not in cause_in(context) or not steps:
                return life_terminal.something(context, call, stopped)
            return Reply([steps.pop(0)])

        self.ada.given_ask.answer = answer


class WindowTests(FrontendCase):
    def follow(self, about=None):
        for name in ("LOOK", "POLL", "FAST"):
            patched = mock.patch.object(life_view, name, 0.05)
            patched.start()
            self.addCleanup(patched.stop)
        found = life_view.AgentChat(Routes(self.server), {"id": "ada", "name": "ada"}, title="papers" if about else None, about=about)
        following = Following(found)
        self.addCleanup(following.close)
        self.assertTrue(until(lambda: found.life))
        return found, following

    @staticmethod
    def shown(records):
        return [row["text"] if row["event"] != "command" else f"$ {row['command']}" for row in records if row["event"] in ("user", "reply", "command")]

    def test_a_window_has_what_is_said_about_it_and_what_is_executed_there(self):
        self.works()
        window, following = self.follow(self.path)
        window.send("do it")
        self.assertTrue(until(lambda: {"do it", "$ echo hi", "done"} <= set(self.shown(following.records)), 60))
        self.settled(self.ada)
        self.assertEqual((window.title, "by the way" in self.shown(following.records)), ("papers", False))
        self.assertEqual(self.shown(window.transcript_records()), ["do it", "$ echo hi", "done"])
        command = next(row for row in window.transcript_records() if row["event"] == "command")
        self.assertEqual(life_view.lines(command), [("$ echo hi  · exit 0", "dim"), ("  hi", "dim")])
        self.assertEqual([one for _, one in life_view.details([command])][0][1:], ["          hi"])
        again, before = self.follow(self.path)
        self.assertTrue(until(lambda: len(self.shown(before.records)) == 3))
        self.assertEqual(self.shown(before.records), ["do it", "$ echo hi", "done"])
        self.assertEqual(self.ada.world_chat.meta("main")["unread"], 2)  # the window does not have all of it

        main, following = self.follow()
        self.assertTrue(until(lambda: len(self.shown(following.records)) == 3))
        self.assertEqual([life_view.lines(row)[-1] for row in following.records if row["event"] in ("user", "reply")],
                         [("› do it  [papers]", "bold"), ("  [papers]", "dim"), ("answer", "by the way")])

    def test_the_command_of_the_chat(self):
        there = str(self.folder("notes"))
        switched, found = [], bare_chat(host=Routes(self.server), identity={"id": "ada", "name": "ada"})
        found._switch = lambda host, chat, title, about=None: (switched.append((chat, title, about)), setattr(found, "conversation", SimpleNamespace(about=about, read_only=False)))
        found.problem = lambda error: found.notes.append(str(error))

        def run(words):
            tasks = []
            found.app.create_background_task = tasks.append
            found.do_workspaces(words)
            asyncio.run(tasks[0])

        run("connect " + there)
        run("papers")
        run("main")
        self.assertEqual([(chat, title, about and about.startswith("/App/terminal/")) for chat, title, about in switched],
                         [("main", "notes", True), ("main", "papers", True), ("main", "Main conversation", None)])
        run("disconnect notes")
        run("connect " + str(self.root / "none"))
        run("open nothing")
        self.assertEqual(found.notes[0], "notes disconnected")
        self.assertIn("there is no folder", found.notes[1])
        self.assertIn("no workspace 'nothing'", found.notes[2])
        rows = []

        async def choose(title, lines, **_):
            rows.extend(lines)
            return 1

        found._view = lambda view: view
        with mock.patch.object(views, "choose", choose):
            run("")
        self.assertEqual([line.split()[0] for line in rows], ["Main", "papers", "notes"])
        self.assertIn("disconnected", rows[2])
        self.assertEqual(switched[-1][1], "papers")


class CommandLineTests(FrontendCase):
    def run_line(self, *words):
        with mock.patch.object(frontends, "connect", lambda: Routes(self.server)), contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main([*words, "--identity", "ada"]), 0)
        return out.getvalue()

    def test_connected_said_shown_and_disconnected(self):
        self.works()
        self.assertIn("connected notes", self.run_line("workspaces", "connect", str(self.folder("notes"))))
        self.assertEqual(self.run_line("say", "do it", "--workspace", "papers").split("\n"), ["done", "", "by the way", ""])
        self.assertTrue(until(lambda: self.ask("workspaces", workspace=self.path)["workspace"]["commands"][0]["state"] == "ended"))
        shown = self.run_line("workspaces", "show", "papers").splitlines()
        self.assertEqual([line.split("  ", 2)[-1] for line in shown[1:]], ["you: do it", "$ echo hi  · exit 0", "it: done"])
        self.assertIn("disconnected notes", self.run_line("workspaces", "disconnect", "notes"))
        self.assertEqual([line.split()[:2] for line in self.run_line("workspaces").splitlines()], [["papers", "connected"], ["notes", "disconnected"]])
        self.assertEqual([row["title"] for row in json.loads(self.run_line("workspaces", "list", "--json"))], ["papers", "notes"])
        self.ada.pause()
        self.assertIn("goes on", self.run_line("workspaces", "connect", str(self.folder("notes"))))


del FrontendCase


if __name__ == "__main__":
    unittest.main()
