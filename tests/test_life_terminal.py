"""The workspaces of an agent's world and the folders and machines they stand for: what a participant connects is checked and occurs in the world,
commands are executed there, messages are about them, and a wake has the instructions of the place. The other machine is the program that is sent
to one, executed here without SSH."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_life_agent import Handler  # first: it finds the packages
from test_life_chat import PERSON, TalkCase, on_host
from test_life_world import LifeWorldCase, until
from test_ssh_transport_and_workspace import _local_bridge_spawn

from earlier_worlds import before_ticks
from harness.core import ssh
from harness.sdk import Problem
from harness_agent import host
from harness_agent.agent import Reply, context as context_module
from harness_agent.identity import take
from harness_agent.memory import state
from harness_agent.memory.state import Identity
from harness_agent.places import places
from harness_agent.runtime import world_outside
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import NoSuchObject
from test_world_agent_wake import cause_in
from test_world_objects import a_file
from world_entries import asked

TERMINAL = "/App/terminal"
CHAT = "/App/chat"


def python(code):
    return f"{'& ' if os.name == 'nt' else ''}'{sys.executable}' -c \"{code}\""


def something(context, _call, _stopped):
    return Reply([] if any(entry["from"] == "call" for entry in context) else [asked("/Agent/memory", "create", text="noted")])


class WorkspaceCase(TalkCase):
    def setUp(self):
        self.pool = ssh.SshPool(spawn_fn=_local_bridge_spawn)
        patched = mock.patch.object(ssh, "POOL", self.pool)
        patched.start()
        super().setUp()
        self.addCleanup(patched.stop)
        self.addCleanup(self.pool.close_all)
        for life in (self.ada, self.bo):
            self.settled(life)
            life.given_ask.asked.clear()

    def made(self, identity, **given):
        """In each wake the model does something, unless the test says otherwise: the next one is due too."""
        life = super().made(identity, **given)
        life.given_ask.answer = something
        return life

    def folder(self, name="papers", **files):
        folder = self.root / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, text in files.items():
            (folder / f"{file}.md").write_text(text, encoding="utf-8")
        return folder

    def connect(self, folder, far=False, **more):
        place = {"ssh": {"host": "far", "user": "ada", "folder": str(folder)}} if far else {"folder": str(folder)}
        return self.ask("workspaces", action="connect", place=place, **more)["workspace"]

    def executed(self, path, command, **more):
        """What is known of a command once it is over."""
        number = self.call(self.ada, path, "execute", command=command, **more)
        self.assertTrue(until(lambda: self.call(self.ada, path, "read", number=number)["state"] != "started", 60))
        return self.call(self.ada, path, "read", number=number)

    def contexts(self, happen):
        """What the nodes wrote for the wakes that a message caused, without the records."""
        self.settled(self.ada)
        self.ada.given_ask.asked.clear()
        happen()
        self.settled(self.ada)
        return [text for text in self.ada.given_ask.texts(records=False) if "What caused this wake: external event chat/message" in text]

    def ticks(self):
        return [one for one in self.records(self.ada, program="tick") if one.path == "/Agent"]


class ConnectingTests(WorkspaceCase):
    def test_connected_disconnected_and_connected_again(self):
        folder = self.folder()
        before = self.names(self.ada)
        row = self.connect(folder)
        self.assertEqual((row["place"], row["title"], row["state"], row["creator"], row["running"], row["last_command"]),
                         ({"folder": str(folder)}, "papers", "connected", on_host(USER), 0, None))
        path = row["workspace"]
        self.assertEqual(self.connect(folder / ".." / "papers"), row)
        self.assertEqual(self.connect(folder, title="Mine")["title"], "Mine")
        gone = self.ask("workspaces", action="disconnect", workspace=path)
        self.assertEqual((gone["workspace"]["state"], len(gone["workspaces"])), ("disconnected", 1))
        with self.assertRaisesRegex(Exception, "disconnected"):
            self.call(self.ada, path, "execute", command="ls")
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertEqual(self.ask("workspaces")["workspaces"][0]["state"], "disconnected")
        again = self.connect(folder)
        self.assertEqual((again["workspace"], again["state"], self.names(self.ada, TERMINAL)), (path, "connected", [path.rpartition("/")[2]]))
        self.assertEqual(self.names(self.ada), before)  # nothing of the folder is in the world

    def test_what_is_refused(self):
        Identity("cy", create=True)
        chosen = self.root / "chosen"
        state.create("di", work_directory=chosen)
        (chosen / "in").mkdir()
        mine = self.ada.identity.world_directory
        (mine / "in").mkdir()
        (self.root / "file").write_text("x")
        for place, reason in (({"folder": str(self.root / "none")}, "no folder"), ({"folder": "papers"}, "no folder"), ({"folder": ""}, "no folder"),
                              ({"folder": str(self.root / "file")}, "no folder"), ({}, "a workspace is"), ("x", "a workspace is"), (None, "a workspace is"),
                              *(({"folder": str(over)}, "work directory of") for over in (
                                  mine, mine / "in", mine.parent, self.bo.identity.world_directory, Identity("cy").world_directory.parent, chosen, chosen / "in", self.root)),
                              ({"ssh": {"host": "-x"}}, "valid host"), ({"ssh": {"host": "far", "folder": str(self.root / "none")}}, "no folder")):
            with self.subTest(str(place)), self.assertRaisesRegex(Problem, reason) as refused:
                self.ask("workspaces", action="connect", place=place)
            if reason != "valid host":  # that is in the words of ssh
                self.assertTrue(refused.exception.zh and refused.exception.fix_zh, place)
            with self.subTest(str(place)), self.assertRaisesRegex(Problem, reason):  # nor by the route for all that a participant does
                self.post(component="terminal", kind="connect", content={"place": place})
        self.assertEqual(self.ask("workspaces")["workspaces"], [])
        for body in ({"action": "disconnect", "workspace": "/App/terminal/none"}, {"workspace": "/App/chat"}, {"action": "none"}):
            with self.assertRaises(Problem):
                self.ask("workspaces", **body)

    def test_what_is_in_the_work_directory_is_an_object_and_what_is_connected_is_not(self):
        folder = self.folder(owners="mine")
        there = self.connect(folder)["workspace"]
        (self.ada.identity.world_directory / "d").mkdir()
        self.executed(TERMINAL, python("open('made.txt','w').write('by a command')"))
        self.call(self.ada, "/d", "create", name="own.txt", text="by a program")
        self.assertEqual(self.names(self.ada), ["App", "Agent", "d", "made.txt"])
        self.assertEqual([self.content(self.ada, path) for path in ("/made.txt", "/d/own.txt")], [
            a_file(b"by a command"), a_file(b"by a program") | {"permissions": {"*": {"*": True}, "change_permissions": {self.ada.world.resolve("/Agent").id: True}}}])
        for path in ("/App/made.txt", f"{TERMINAL}/made.txt", "/owners.md", f"{there}/owners.md", (folder / "owners.md").as_posix(),
                     "https://example.org/a", "/https://example.org/a", "/App/browser/https://example.org/a", "/App/chat/https://discord.com"):
            with self.subTest(path), self.assertRaises(NoSuchObject):
                self.content(self.ada, path)

    def test_a_connected_folder_is_no_work_directory(self):
        for number, far in enumerate((False, True)):
            folder = self.folder(f"connected{number}")
            (folder / "in").mkdir()
            path = self.connect(folder, far)["workspace"]
            for closed in (False, True):  # who connected it is alive here, or is not
                if closed:
                    self.service.close_life("ada")
                for target in (folder, folder / "in", folder / "in" / "deeper"):
                    with self.subTest(far=far, closed=closed, target=target.name), self.assertRaisesRegex(state.WorkspaceError, "connected.*'ada'"):
                        state.create("cy", work_directory=target)
                    self.assertNotIn("cy", state.identities())
            self.assertEqual(([one.name for one in folder.iterdir()], list((folder / "in").iterdir())), (["in"], []))
            self.ada = self.service.life("ada")
            self.settled(self.ada)
            self.ask("workspaces", action="disconnect", workspace=path)
            (folder / "in").rmdir()
            state.create("cy", work_directory=folder)
            with self.assertRaisesRegex(Problem, "work directory of cy"):
                self.connect(folder, far)
            state.delete("cy")

    def test_a_backup_restored_where_its_work_directory_is_connected(self):
        folder = self.root / "work"
        cy = state.create("cy", work_directory=folder)
        take.backup(cy, self.root / "cy.backup", "secret")
        state.delete("cy")
        self.connect(folder)
        with self.assertLogs("harness_agent.identity.take", "WARNING"):
            take.restore(self.root / "cy.backup", "secret")
        cy = self.service.life("cy")
        self.assertEqual((cy.identity.world_directory, cy.identity.chosen_world()), (cy.identity.directory / "world", None))
        self.assertEqual((self.names(cy), list(folder.iterdir())), (["App", "Agent"], []))

    def test_while_the_world_is_stopped(self):
        folder = self.folder(AGENTS="One.")
        path = self.connect(folder)["workspace"]
        self.ada.pause()
        (folder / "AGENTS.md").write_text("Two.")
        self.assertIsNone(self.ask("workspaces", action="disconnect", workspace=path)["workspace"])
        self.assertIsNone(self.connect(self.folder("more")))
        self.say("hello", about=path)
        self.say("besides")
        self.assertEqual([(one["text"], one.get("about")) for one in self.ask("chat")["waiting"]], [("hello", path), ("besides", None)])
        self.assertEqual([one["text"] for one in self.ask("chat", about=path)["waiting"]], ["hello"])
        self.ada.resume()
        self.assertEqual([row["state"] for row in self.ask("workspaces")["workspaces"]], ["disconnected", "connected"])
        self.assertEqual(self.ask("workspaces", workspace=path)["workspace"]["instructions"].count("Two."), 1)


class CommandsCase:
    """What holds for a folder here and on another machine."""

    far = False

    def test_two_workspaces_have_their_own_commands(self):
        folders = [self.folder(name) for name in ("one", "two")]
        paths = [self.connect(folder, self.far)["workspace"] for folder in folders]
        before = self.names(self.ada)
        for path, text in zip(paths, "ab"):
            number = self.call(self.ada, path, "execute", command=python(f"open('made.txt','w').write('{text}'); print('done {text}')") + "; exit 3")
            self.assertEqual(number, 1)
        for path, folder, text in zip(paths, folders, "ab"):
            self.assertTrue(until(lambda: self.call(self.ada, path, "read", number=1)["state"] == "ended", 60))
            told = self.call(self.ada, path, "read", number=1)
            self.assertEqual((told["exit_code"], told["output"]), (3, f"done {text}\n"))
            self.assertEqual((folder / "made.txt").read_text(), text)
        self.assertEqual(self.names(self.ada), before)
        self.assertEqual(self.content(self.ada, TERMINAL)["commands"], [])
        rows = self.ask("workspaces")["workspaces"]
        self.assertEqual([(row["running"], row["last_command"] is None) for row in rows], [(0, False), (0, False)])
        read = self.ask("workspaces", workspace=[paths[0]])["workspace"]
        self.assertEqual([(one["number"], "output" in one) for one in read["commands"]], [(1, False)])
        self.assertEqual(self.ask("workspaces", workspace=paths[0], number=["1"])["command"]["output"], "done a\n")

    def test_too_long(self):
        path = self.connect(self.folder(), self.far)["workspace"]
        # The time includes the start of the shell, and is given before it: there is no signal to wait for.
        told = self.executed(path, "echo begun; sleep 60", seconds=10)
        self.assertEqual((told["state"], told["output"]), ("failed", "begun\n"))
        self.assertIn("10 seconds", told["reason"])
        told = self.executed(path, python("print('a' * 150000 + 'x' * 50000)"))
        self.assertEqual(told["state"], "ended")
        self.assertEqual((told["output"][-10:], told["left_out"]), ("x" * 9 + "\n", 200_001 - 30_000))

    def test_one_that_had_begun_is_not_executed_again(self):
        folder = self.folder()
        path = self.connect(folder, self.far)["workspace"]
        self.call(self.ada, path, "execute", command=python("import time; open('marks','a').write('x'); time.sleep(60)"))
        self.assertTrue(until(lambda: (folder / "marks").exists() and (folder / "marks").read_text() == "x", 60))
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertTrue(until(lambda: self.call(self.ada, path, "read", number=1)["state"] == "failed"))
        self.assertEqual(self.call(self.ada, path, "read", number=1)["reason"], world_outside.INTERRUPTED)
        self.assertEqual((folder / "marks").read_text(), "x")

    def test_a_folder_that_is_gone(self):
        folder = self.folder()
        path = self.connect(folder, self.far)["workspace"]
        folder.rmdir()
        told = self.executed(path, "echo hi")
        self.assertEqual((told["state"], bool(told["reason"])), ("failed", True))

    def test_the_instructions(self):
        root = self.folder("repo", AGENTS="Use tabs. @more.md", more="And be brief.")
        (root / ".git").mkdir()
        folder = self.folder("repo/below", CLAUDE="Only here.")
        self.folder(".", AGENTS="Above the root.")
        path = self.connect(folder, self.far)["workspace"]

        [context] = self.contexts(lambda: self.say("look at this", about=path))
        parts = [context.find(text) for text in ("What caused this wake: external event chat/message", f"The instructions of {path}, to which /App/{PERSON}/1",
                                                 "Use tabs.", "And be brief.", "Only here.")]
        self.assertEqual(parts, sorted(parts))
        self.assertGreater(parts[0], 0)
        self.assertNotIn("Above the root.", context)
        shown = self.call(self.ada, path, "read")
        self.assertIn(shown["instructions"], context)

        (folder / "CLAUDE.md").write_text("Something else.")
        ticks = len(self.ticks())
        [context] = self.contexts(lambda: self.say("and now", about=path))
        self.assertIn("Something else.", context)
        self.assertNotIn("Only here.", context)
        self.assertEqual(len(self.ticks()), ticks + 1)  # the link in it is no other thing that came
        self.assertGreater(self.call(self.ada, path, "read")["instructions_time"], shown["instructions_time"])

        [without] = self.contexts(lambda: self.say("of nothing"))
        self.assertIn(f"What caused this wake: external event chat/message, about /App/{PERSON}/3, with the value 100.", without)
        self.assertNotIn("The instructions of", without)
        for file in (folder / "CLAUDE.md", root / "AGENTS.md"):
            file.unlink()
        [nothing] = self.contexts(lambda: self.say("again", about=path))
        self.assertIn(f"about /App/{PERSON}/4,", nothing)
        self.assertNotIn("The instructions of", nothing)


    def test_a_wake_by_a_command_that_is_over_has_the_instructions(self):
        path = self.connect(self.folder("repo", AGENTS="Use tabs."), self.far)["workspace"]
        self.settled(self.ada)
        self.ada.given_ask.asked.clear()
        self.executed(path, "echo hi")
        self.settled(self.ada)
        [context] = [text for text in self.ada.given_ask.texts(records=False) if "external event terminal/ended" in text]
        self.assertIn(f"about {path}, with the value", context)
        self.assertIn(f"The instructions of {path} itself:\n{self.call(self.ada, path, 'read')['instructions']}", context)
        self.assertEqual(context.count("Use tabs."), 1)


class FolderTests(CommandsCase, WorkspaceCase):
    def test_a_folder_that_has_the_records_in_it(self):
        high = self.folder("high")
        self.folder("high/tmp/deep")
        path = self.connect(high)["workspace"]
        with mock.patch.object(tempfile, "tempdir", str(high / "tmp" / "deep")):
            told = self.executed(path, python("import os; print(sorted(os.listdir('.')), os.listdir('tmp/deep') != [])"))
        self.assertEqual((told["state"], told["output"]), ("ended", "['tmp'] True\n"))

    def test_nothing_is_asked_of_git(self):
        path = self.connect(self.folder())["workspace"]
        with mock.patch("harness_workspace.worker._git_snapshot", side_effect=AssertionError("asked")):
            self.assertEqual(self.executed(path, "echo hi")["output"], "hi\n")
            self.assertEqual(self.executed(TERMINAL, "echo hi")["output"], "hi\n")


class MachineTests(CommandsCase, WorkspaceCase):
    far = True

    def test_what_a_machine_is_called(self):
        folder = self.folder()
        row = self.connect(folder, True)
        self.assertEqual(row["place"], {"ssh": {"target": "ada@far", "folder": str(folder)}})
        self.assertEqual((row["title"], "ssh:%2F%2Fada@far%2F" in row["workspace"]), ("papers @ ada@far", True))

    def test_a_connection_that_is_lost(self):
        folder = self.folder()
        path = self.connect(folder, True)["workspace"]
        self.call(self.ada, path, "execute", command=python("import time; open('marks','a').write('x'); time.sleep(60)"))
        self.assertTrue(until(lambda: (folder / "marks").exists(), 60))
        self.pool.get({"target": "ada@far"})._proc.kill()
        self.assertTrue(until(lambda: self.call(self.ada, path, "read", number=1)["state"] == "failed", 60))
        self.assertIn("connection was lost", self.call(self.ada, path, "read", number=1)["reason"])
        self.assertEqual(self.executed(path, "echo hi")["output"], "hi\n")

    def test_a_machine_that_does_not_answer_holds_up_no_message(self):
        path = self.connect(self.folder(AGENTS="Be brief."), True)["workspace"]
        go = threading.Event()
        self.addCleanup(go.set)
        with mock.patch("harness_agent.runtime.life_terminal.LOOK", 0.2), \
                mock.patch("harness_agent.runtime.life_terminal._instructions", side_effect=lambda *_: go.wait(30) and None):
            begun = time.monotonic()
            [context] = self.contexts(lambda: self.say("hello", about=path))
            self.assertLess(time.monotonic() - begun, 20)
        self.assertIn("Be brief.", context)  # what is known


class MessageTests(WorkspaceCase):
    def test_what_is_said_in_a_workspace(self):
        path, other = (self.connect(self.folder(name))["workspace"] for name in ("one", "two"))
        said = {}

        def answer(context, _call, _stopped):
            """Read the message, have a command executed where it is about, and say so there."""
            calls = [entry for entry in context if entry["from"] == "call"]
            if "external event chat/message" not in cause_in(context) or said.get("over"):
                return something(context, None, None)
            if not calls:
                return Reply([asked(CHAT, "read", participant=on_host(USER))])
            message = next(one for one in calls[0]["result"]["messages"] if "about" in one["content"])
            if len(calls) == 1:
                return Reply([asked(message["content"]["about"], "execute", command="echo hi")])
            if len(calls) == 2:
                return Reply([asked(CHAT, "send", participant=on_host(USER), content={"text": "done", "about": message["content"]["about"]})])
            said["over"] = until(lambda: any(payload["busy"] for payload in handler.payloads), 60)  # the stream says it while the model executes
            return Reply()

        self.settled(self.ada)
        self.say("before")
        self.settled(self.ada)
        handler = Handler()
        self.ada.given_ask.answer = answer
        thread = threading.Thread(target=host.api["stream"](self.server, {"identity": "ada", "about": path}), args=(handler,), daemon=True)
        thread.start()
        self.assertTrue(self.say("do it", about=path)["message_id"].endswith("/2"))
        self.assertTrue(until(lambda: said.get("over"), 60))
        self.settled(self.ada)
        self.say("after")
        shown = self.ask("chat", about=path)
        self.assertEqual([(row["seq"], row["event"], row["text"], row["about"]) for row in shown["records"]],
                         [(2, "user", "do it", path), (3, "reply", "done", path)])
        self.assertEqual((shown["complete"], shown["newest_seq"], shown["meta"]["unread"], shown["about"]), (True, 4, 1, path))
        self.assertTrue(until(lambda: [row["text"] for payload in handler.payloads for row in payload["records"] if row["state"] != "sending"] == ["do it", "done"]))
        self.assertEqual(self.ask("chat", about=other)["records"], [])
        self.assertEqual([row["text"] for row in self.ask("chat")["records"]], ["before", "do it", "done", "after"])
        self.assertTrue(until(lambda: self.ask("workspaces", workspace=path)["workspace"]["commands"][0]["state"] == "ended"))
        self.assertEqual([row["preview"] for row in self.ask("chats", about=path)["chats"]], ["done"])
        self.assertEqual((self.ask("chats", about=other)["chats"], self.ask("chats", about=path, q="after")["chats"]), ([], []))
        self.assertEqual([[hit["seq"] for hit in self.ada.world_chat.find(text, 5, path)] for text in ("do", "before")], [[3, 2], []])
        for route in ("say", "chat", "stream", "stop", "chats", "dialogue"):
            with self.subTest(route), self.assertRaisesRegex(Problem, "no object"):
                self.ask(route, text="x", about="/App/terminal/none")

    def test_the_pages(self):
        path = self.connect(self.folder())["workspace"]
        with self.ada._world_lock:
            for number in range(1, 13):
                self.assertTrue(self.ada._world_event(self.message(str(number), path if number % 2 else None)).entered)

        def seqs(**asked):
            page = self.ask("chat", about=path, **asked)
            return [row["seq"] for row in page["records"]], page["has_more"]

        self.assertEqual(seqs(), ([1, 3, 5, 7, 9, 11], False))
        self.assertEqual(seqs(limit="2"), ([9, 11], True))
        self.assertEqual(seqs(limit="2", before="9"), ([5, 7], True))
        self.assertEqual(seqs(limit="2", before="4"), ([1, 3], False))
        self.assertEqual(seqs(after="7"), ([9, 11], False))
        self.assertEqual(seqs(after="12"), ([], False))

    @staticmethod
    def message(text, about):
        return {"component": "chat", "kind": "message", "participant": on_host(USER), "object": None,
                "content": {"text": text} | ({"about": about} if about else {})}

    def test_what_goes_on_there(self):
        path, other = (self.connect(self.folder(name))["workspace"] for name in ("one", "two"))
        self.settled(self.ada)
        go, seen = threading.Event(), []
        self.addCleanup(go.set)

        def answer(context, _call, _stopped):
            seen.append(context[-1].get("text", ""))
            go.wait(30)
            return something(context, None, None)

        self.ada.given_ask.answer = answer

        def goes_on(**about):
            shown = self.ask("chat", **about)
            return shown["busy"], shown["live"] is not None

        self.call(self.ada, path, "execute", command="echo hi")
        self.assertTrue(until(lambda: any("terminal/ended" in text for text in seen), 60))
        self.assertEqual([goes_on(about=path), goes_on(about=other), goes_on()], [(True, True), (False, False), (False, False)])
        go.set()
        self.settled(self.ada)
        go.clear()
        self.say("hello", about=path)
        self.assertTrue(until(lambda: any("chat/message" in text for text in seen), 60))
        self.assertEqual([goes_on(about=path), goes_on(about=other), goes_on()], [(True, True), (False, False), (True, True)])
        self.assertFalse(self.ask("stop", about=other)["stopped"])
        self.assertTrue(self.ask("stop", about=path)["stopped"])
        go.set()

    def test_what_is_sent_to_another_agent_says_nothing_of_it(self):
        path = self.connect(self.folder())["workspace"]
        self.call(self.ada, CHAT, "send", participant=on_host("bo"), content={"text": "hi", "about": path})
        self.assertTrue(until(lambda: "1" in self.names(self.bo, f"{CHAT}/harness:ada")))  # the conversation is there from the start
        self.assertEqual(self.content(self.bo, f"{CHAT}/harness:ada/1")["content"], {"blocks": [{"type": "text", "text": "hi"}]})
        self.assertEqual(self.content(self.ada, f"{CHAT}/harness:bo/1")["content"]["about"], path)

    def test_a_linked_object_that_cannot_be_read_keeps_nobody_from_being_woken(self):
        """What a link leads to is read in the same way whatever it is: here what takes arguments, a file, and a directory."""
        (self.ada.identity.world_directory / "notes.txt").write_bytes(b"\xff")
        (self.ada.identity.world_directory / "d").mkdir()
        for about in (CHAT, "/notes.txt", "/d", "/App", "/Agent/memory"):
            with self.subTest(about):
                [context] = self.contexts(lambda: self.say("hello", about=about))
                self.assertNotIn("instructions of", context)


    def test_the_instructions_of_an_object_that_contains_a_link_to_itself_are_there_once(self):
        class Me:
            path = staticmethod(lambda path: path)
            links = staticmethod(lambda _path: {"self": "/a", "other": "/b", "again": "/b"})
            reads = staticmethod(lambda path, _program: {"instructions": f"Of {path}."})

        page = SimpleNamespace(me=Me, kept={})
        self.assertEqual(context_module._instructions(page, "/a"), ["The instructions of /a itself:\nOf /a.",
                                                                   "The instructions of /b, to which /a contains a link:\nOf /b."])


class BroughtTests(WorkspaceCase):
    def test_the_places_that_were_connected_before(self):
        cy, one, two = Identity("cy"), self.folder("one", AGENTS="Be brief."), self.folder("two")
        places.store(cy, [{"id": "one", "kind": "folder", "title": "folder · one", "folder": str(one)},
                          {"id": "two", "kind": "ssh", "title": "two @ far", "host": "far", "target": "far", "folder": str(two)},
                          {"id": "gone", "kind": "folder", "title": "folder · gone", "folder": str(self.root / "gone")},
                          {"id": "browser", "kind": "browser", "title": "browser"}])
        file = cy.directory / "places.json"
        before = file.read_bytes()

        def titles(count):
            life = self.service.life("cy")
            self.assertTrue(until(lambda: len(life.world_terminal.rows()) >= count and not life.world_terminal._bringing.is_alive(), 60))
            self.settled(life)
            return life, [(row["title"], row["state"], row["creator"]) for row in life.world_terminal.rows()]

        with contextlib.redirect_stdout(io.StringIO()) as said:
            life, found = titles(2)
        self.assertEqual(found, [("one", "connected", on_host(USER)), ("two @ far", "connected", on_host(USER))])
        self.assertIn("gone is not connected", said.getvalue())
        self.assertIn("Be brief.", self.call(life, life.world_terminal.rows()[0]["workspace"], "read")["instructions"])
        self.ask("workspaces", identity="cy", action="disconnect", workspace=life.world_terminal.rows()[1]["workspace"])
        self.service.close_life("cy")
        self.folder("gone")
        life, found = titles(3)
        self.assertEqual(found, [("one", "connected", on_host(USER)), ("two @ far", "disconnected", on_host(USER)), ("gone", "connected", on_host(USER))])
        self.assertEqual(len([one for one in self.records(life, program="receive") if one.path == TERMINAL and one.arguments["kind"] == "connect"]), 3)
        self.assertEqual(file.read_bytes(), before)
        self.assertEqual(sorted(life.places), ["browser", "commons"])  # nothing else opens what was a folder or a machine there

    def test_a_world_that_is_put_aside(self):
        folder = self.folder()
        path = self.connect(folder)["workspace"]
        self.executed(path, "echo hi")
        self.say("hello", about=path)
        self.ask("workspaces", action="disconnect", workspace=path)
        self.settled(self.ada)
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            self.ada = self.service.life("ada")
        self.assertEqual([row["state"] for row in self.ask("workspaces")["workspaces"]], ["disconnected"])
        self.assertEqual(self.ask("workspaces", workspace=path, number="1")["command"]["output"], "hi\n")
        self.assertEqual([row["text"] for row in self.ask("chat", about=path)["records"]], ["hello"])

    def test_in_a_world_that_was_there(self):
        """One that began with an earlier Agent, and is opened, closed and opened again."""
        with before_ticks(Identity("cy"), time.time):
            pass
        path = None
        for number in (1, 2):
            life = self.service.life("cy")
            self.settled(life)
            path = path or self.ask("workspaces", identity="cy", action="connect", place={"folder": str(self.folder(AGENTS="One."))})["workspace"]["workspace"]
            self.folder(AGENTS=f"Text {number}.")
            self.settled(life)
            life.given_ask.asked.clear()
            self.say("hello", identity="cy", about=path)
            self.settled(life)
            [context] = [text for text in life.given_ask.texts() if "What caused this wake: external event chat/message" in text]
            self.assertIn(f"Text {number}.", context)
            self.service.close_life("cy")


del TalkCase, LifeWorldCase, CommandsCase


if __name__ == "__main__":
    unittest.main()
