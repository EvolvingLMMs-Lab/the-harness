"""What an agent did, as the frontends are given it (`harness_agent.runtime.life_steps`, the route `steps`): for which conversation it was, each step in its order with what became of
it, while a wake goes on and after the life was opened again. The model is a `StandIn`; the lives, the service and the commands are the real ones."""

from __future__ import annotations

import threading
import unittest

from test_life_terminal import CHAT, TERMINAL, WorkspaceCase, python  # first: it finds the packages

from harness.sdk import Problem
from harness.words import KINDS, OWN_TOOLS, PROGRAMS, WORDS
from harness_agent.agent import INITIAL_AGENT, Reply, context
from harness_agent.app import natives
from harness_agent.app.consent import WITHDRAW
from harness_agent.app.terminal import NOTE
from harness_agent.memory.state import Identity
from harness_agent.runtime.own_tools import OwnTools
from harness_agent.runtime.world_exchange import USER
from harness_agent.world.backends import WorkDirectory
from earlier_worlds import STORED, lay
from test_life_chat import PERSON, PERSON_THERE, on_host
from test_life_world import until
from test_world_agent_wake import cause_in
from world_entries import allow, asked


def told(id, kind, title, paths=(), **outcome):
    """What an external agent says of a tool that it used."""
    return {"id": id, "kind": kind, "title": title, "paths": list(map(str, paths)), "input": None, "output": ""} | outcome


def sends(text):
    return asked(CHAT, "send", participant=on_host(USER), content={"text": text})


class StepsCase(WorkspaceCase):
    def setUp(self):
        super().setUp()
        allow(self.ada)
        self.work = self.ada.identity.world_directory
        self.settled(self.ada)

    def does(self, *rounds, when="external event chat/message", then=()):
        """For a message the model makes the calls of each round, one round after another; for what comes of a command those of `then`."""
        def answer(context, _call, _stopped):
            made = [entry for entry in context if entry["from"] == "call"]
            if when in cause_in(context):
                counts = [sum(map(len, rounds[:number])) for number in range(len(rounds))]
                return Reply(rounds[counts.index(len(made))] if len(made) in counts else [])
            return Reply([] if made or f"external event {TERMINAL.rpartition('/')[2]}/" not in cause_in(context) else list(then))

        self.ada.given_ask.answer = answer

    def by_itself(self, use):
        """For a message the model is an external agent: it goes on by itself, with tools of its own."""
        def answer(context, call, stopped):
            if "external event chat/message" in cause_in(context):
                use(OwnTools(call, self.work), call, stopped)
            return Reply(text="done")

        self.ada.given_ask.answer = answer

    def works(self, **asked):
        return self.ask("steps", **asked)["works"]

    def one(self, **asked):
        works = self.works(**asked)
        self.assertEqual(len(works), 1, works)
        return works[0]

    @staticmethod
    def names(step):
        return step.get("own_tool") or step["program"]


class DoneTests(StepsCase):
    def test_a_task(self):
        """It reads, changes and executes, of each one that fails."""
        (self.work / "drafts").mkdir()
        (self.work / "notes.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
        self.does([asked("/notes.md", "read")], [asked("/none.md", "read")], [asked("/notes.md", "write", text="one\n"), asked("/drafts", "create", name="plan.md", text="a plan"), asked("/Agent", "create", name="top.md", content={"data": {"$bytes": "eA=="}})],
                  [asked(TERMINAL, "execute", command=python("print('fine')")), asked(TERMINAL, "execute", command=python("print('wrong'); raise SystemExit(3)"))],
                  [asked("/Agent/memory", "create", text="noted"), sends("On it")], then=[sends("Done")])
        self.say("go")
        # The wake that starts the commands ends before they do.
        self.assertTrue(until(lambda: (works := self.works()) and works[0]["state"] == "done" and len(works[0]["steps"]) > 9))
        self.settled(self.ada)
        work = self.one()
        steps = work["steps"]
        self.assertEqual([self.names(one) for one in steps][:9], ["read", "read", "write", "create", "create", "execute", "execute", "create", "send"])
        self.assertEqual((work["state"], [one["state"] for one in steps][:9]), ("done", ["done", "failed", "done", "done", "done", "done", "failed", "done", "done"]))
        read, none, written, created, top, fine, wrong, _, sent, *later = steps
        self.assertEqual((read["files"], read["lines"]), ([{"path": str(self.work / "notes.md"), "name": "notes.md"}], 3))
        self.assertEqual((none["why"], none["reason"]), ("no file", "no object '/none.md': '/' contains no 'none.md'"))
        self.assertEqual([one["files"][0] | {"path": ""} for one in (written, created, top)],
                         [{"path": "", "name": "notes.md", "change": "changed"}, {"path": "", "name": "drafts/plan.md", "change": "created"}, {"path": "", "name": "top.md", "change": "created"}])
        self.assertEqual([(one["exit_code"] > 0, one["lines"]) for one in (fine, wrong)], [(False, 1), (True, 1)])
        self.assertEqual((fine.get("reason"), wrong["reason"]), (None, "wrong"))
        self.assertTrue(all(one["seconds"] > 0 for one in (fine, wrong)))
        self.assertTrue(all(work["time"] <= one["time"] <= work["ended"] for one in steps if "time" in one))
        self.assertEqual(sent["said"], f"/App/{PERSON}/2")
        self.assertEqual({one["said"].rpartition("/")[0] for one in later}, {f"/App/{PERSON}"})  # what came of the commands is of the same work
        self.assertTrue(later)
        whole = self.ask("steps", step=wrong["step"])["step"]
        self.assertEqual(whole["output"].strip(), "wrong")
        self.assertEqual({"output", "record"} & set(wrong), set())
        self.assertEqual((whole["record"]["call"]["arguments"], [one["result"] for one in whole["record"]["executions"]]), (whole["arguments"], [wrong["command"]]))
        self.assertEqual(self.ask("steps", step=read["step"])["step"]["output"].splitlines(), ["one", "two", "three"])
        with self.assertRaises(Problem):
            self.ask("steps", step="0.0")

        self.service.close_life("ada")  # and it is what the world has recorded
        self.ada = self.service.life("ada")
        self.assertEqual(self.one()["steps"], steps)

    def test_what_files_held_before_and_after(self):
        """Each step that changed a file names the execution by which the route gives that, also after the life was opened again."""
        (self.work / "notes.md").write_bytes(b"one\ntwo\n")
        self.does([asked("/notes.md", "read"), asked("/notes.md", "write", text="one\nthree\n"), asked("/Agent", "create", name="b.bin", content={"data": {"$bytes": "AP8="}}), asked("/notes.md", "remove"),
                   asked("/none.md", "remove")])
        self.say("go")
        self.settled(self.ada)
        for _ in range(2):
            read, written, created, removed, failed = self.one()["steps"][:5]
            self.assertEqual(("file_changes" in read, "file_changes" in failed), (False, False))
            found = [self.ask("file_changes", **{name: str(value) for name, value in one["file_changes"].items()}) for one in (written, created, removed)]
            notes, made = ({"path": str(self.work / name), "name": name} for name in ("notes.md", "b.bin"))
            before, after = {"size": 8, "text": "one\ntwo\n"}, {"size": 10, "text": "one\nthree\n"}
            self.assertEqual([one["files"] for one in found], [[notes | {"change": "changed", "before": before, "after": after}], [made | {"change": "created", "before": None, "after": {"size": 2, "data": "AP8="}}],
                                                               [notes | {"change": "removed", "before": after, "after": None}]])
            self.assertEqual([one["execution"] for one in found], [one["file_changes"]["execution"] for one in (written, created, removed)])
            self.assertEqual(self.ask("steps", step=written["step"])["step"]["file_changes"], written["file_changes"])
            self.service.close_life("ada")
            self.ada = self.service.life("ada")
        self.assertEqual(self.ask("file_changes", execution="1")["files"], [])
        for wrong in ({"execution": "999999"}, {"execution": "x"}, {}):
            with self.assertRaises(Problem):
                self.ask("file_changes", **wrong)

    def test_how_many_tokens_were_used(self):
        """For a work that is of all its wakes together, and the context is that of the last; the record of each wake has its own."""
        each = {"input_tokens": 100, "cached_tokens": 80, "output_tokens": 10, "context_tokens": 110, "context_window": 1000}
        self.ada.given_ask.usage = each | {"cost_usd": 0.01}
        there = self.root / "go"
        waits = python(f"import os,time; [time.sleep(0.05) for _ in iter(lambda: os.path.exists(r'{there}'), True)]")
        self.does([asked(TERMINAL, "execute", command=waits)], then=[asked("/Agent/memory", "create", text="noted")])
        answer, seen = self.ada.given_ask.answer, []

        def looked_at(context, *given):
            if any(entry["from"] == "call" for entry in context) and not seen:
                seen.append(self.one())
            return answer(context, *given)

        self.ada.given_ask.answer = looked_at
        self.say("hi")
        self.assertTrue(until(lambda: seen and self.ask("chat")["live"] is None))
        there.write_text("", encoding="utf-8")
        self.assertTrue(until(lambda: self.works()[0]["state"] == "done" and len(self.works()[0]["steps"]) == 2, 30))
        self.settled(self.ada)
        one = {"input_tokens": 200, "cached_tokens": 160, "output_tokens": 20, "context_tokens": 110, "context_window": 1000, "context_share": 0.11}
        self.assertEqual([(work["state"], work["used"]) for work in seen], [("in progress", each | {"context_share": 0.11})])  # after the first request
        both = one | {"input_tokens": 400, "cached_tokens": 320, "output_tokens": 40}
        self.assertEqual([self.one(whole=whole)["used"] for whole in (None, 1)], [both, both])
        records = [row["result"] for row in self.ask("memory")["records"] if (row.get("cause") or {}).get("what") in ("external event chat/message", f"external event {TERMINAL.rpartition('/')[2]}/ended")]
        self.assertEqual([result["used"] for result in records], [one, one])
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        self.assertEqual(self.one()["used"], both)

    def test_nothing_was_done(self):
        self.ada.given_ask.answer = lambda *_: Reply()
        self.say("hi")
        self.settled(self.ada)
        self.assertEqual(self.works(), [])

    def test_only_an_answer(self):
        self.does([sends("hello")])
        self.say("hi")
        self.settled(self.ada)
        self.assertEqual([one["said"] for one in self.one()["steps"]], [f"/App/{PERSON}/2"])

    def test_why_a_program_did_not_do_what_it_was_called_for(self):
        """The world says it in words for the model. Those are kept, and what is certain of them is given by a name."""
        (self.work / "notes.md").write_text("one", encoding="utf-8")
        calls = {"no file": [asked("/none.md", "read"), asked("/notes.md/deeper", "read")],
                 "no object": [asked("/App/nowhere", "read"), asked("/Agent/memory/9999", "read")],
                 "no program": [asked("/notes.md", "fly"), asked("/App", "fly")],
                 "arguments": [asked(TERMINAL, "execute"), asked("/notes.md", "write", text=5), asked("/App/calendar", "create", text="no time")],
                 "failed": [asked(TERMINAL, NOTE), asked("/Agent", "create", name="notes.md", content={"data": {"$bytes": "eA=="}})]}
        self.does(*([one] for ones in calls.values() for one in ones), [sends("Done")])
        self.say("go")
        self.settled(self.ada)
        steps = [one for one in self.one()["steps"] if "said" not in one]
        self.assertEqual([(self.names(one), one["state"], one.get("why")) for one in steps], [(one["program"], "failed", why) for why, ones in calls.items() for one in ones],
                         [one.get("reason") for one in steps])
        self.assertTrue(all(one["reason"] == self.ask("steps", step=one["step"])["step"]["record"]["call"]["failed"] for one in steps))

    def test_it_failed(self):
        def answer(context, call, _stopped):
            if "external event chat/message" in cause_in(context):
                call(asked("/Agent/memory", "create", text="noted"))
                raise RuntimeError("the line was cut")
            return Reply()

        self.ada.given_ask.answer = answer
        self.say("go")
        self.settled(self.ada)
        work = self.one()
        self.assertEqual((work["state"], len(work["steps"])), ("failed", 1))
        self.assertIn("the line was cut", work["reason"])

    def test_what_follows_from_what_it_said(self):
        """That its message was sent is told to it, and what it does then is of the same work."""
        def answer(context, call, _stopped):
            made, cause = any(entry["from"] == "call" for entry in context), cause_in(context)
            return Reply([] if made else [sends("hello")] if "external event chat/message" in cause else [asked("/Agent/memory", "create", text="said")] if "external event chat/sent" in cause else [])

        self.ada.given_ask.answer = answer
        send, repeatable = self.ada._world_performers["chat", "message"]

        def after_the_wake(*given):
            """While the wake goes on that it was sent is of what is done in that, and wakes nothing."""
            self.assertTrue(until(lambda: not self.ada.executing()))
            return send(*given)

        self.ada.register_outside("chat", "message", after_the_wake, repeatable=repeatable)
        self.say("hi")
        self.settled(self.ada)
        self.assertEqual([self.names(one) for one in self.one()["steps"]], ["send", "create"])

    def test_of_which_conversation(self):
        """What it did for another conversation is not shown in this one; what it did for a workspace is in the window of that."""
        path = self.connect(self.folder())["workspace"]
        allow(self.ada, path)
        self.does([asked(path, "execute", command=python("print(1)")), sends("it is executed")])
        self.say("here", about=path)
        self.settled(self.ada)
        self.does([asked("/Agent/memory", "create", text="elsewhere")])
        self.say("there")
        self.settled(self.ada)
        self.assertEqual([[self.names(one) for one in work["steps"]] for work in self.works()], [["execute", "send"], ["create"]])
        self.assertEqual([[self.names(one) for one in work["steps"]] for work in self.works(about=path)], [["execute", "send"]])
        branch = f"branch:/App/{PERSON}/2"  # what was said until there
        self.assertEqual(self.works(chat=branch), self.works()[:1])

    def test_page_by_page(self):
        self.does([asked("/Agent/memory", "create", text="noted")])
        for text in "abcde":
            self.say(text)
            self.settled(self.ada)
        everything = self.works()
        self.assertEqual(len(everything), 5)
        last = self.ask("steps", limit=2)
        before = self.ask("steps", limit=10, before=last["before"])
        self.assertEqual((before["works"] + last["works"], before["before"]), (everything, None))
        self.assertEqual(self.works(since=everything[3]["time"]), everything[3:])
        self.assertEqual(self.works(record=everything[3]["work"]), everything[3:])
        with self.assertRaises(Problem):
            self.ask("steps", before="x")

    def test_more_than_the_record_of_a_wake_keeps(self):
        """While the life is open all of it is known; after that what else was recorded is, and how many more there were."""
        def use(own, call, _stopped):
            for number in range(40):
                own.did(told(str(number), "read", f"Read {number}.md", [self.work / f"{number}.md"], output="x" * 900))
            call(asked("/Agent/memory", "create", text="noted"))
            own.did(told("e", "execute", "npm test", output="3 passed", input={"command": "npm test"}))

        self.by_itself(use)
        self.say("go")
        self.settled(self.ada)
        self.assertEqual((len(self.one()["steps"]), "not_recorded" in self.one()), (42, False))
        self.service.close_life("ada")
        self.ada = self.service.life("ada")
        work = self.one()
        self.assertEqual([self.names(one) for one in work["steps"]][-2:], ["create", "execute"])
        self.assertEqual(len(work["steps"]) + work["not_recorded"], 42)


class OwnToolTests(StepsCase):
    def test_an_external_agent(self):
        (self.work / "notes.md").write_text("one", encoding="utf-8")

        def use(own, call, _stopped):
            own.did(told("1", "read", "Read notes.md", [self.work / "notes.md"], output="one", input={"file_path": "notes.md"}))
            (self.work / "notes.md").write_text("two", encoding="utf-8")
            own.did(told("2", "edit", "Edit notes.md", [self.work / "notes.md"], input={"old_string": "one", "new_string": "two"}))
            own.did(told("3", "execute", "npm test", output="1 failed", exit_code=1, failed="1 failed", input={"command": "npm test"}))
            own.did(told("4", "edit", "Edit none.md", [self.work / "none.md"], failed="no such file"))
            call(sends("One test fails"))

        self.by_itself(use)
        self.say("go")
        self.settled(self.ada)
        read, edited, executed, failed, said = self.one()["steps"]
        self.assertEqual((read["own_tool"], read["state"], read["lines"], read["files"][0]["name"]), ("read", "done", 1, "notes.md"))
        self.assertEqual((edited["state"], edited["files"]), ("done", [{"path": str(self.work / "notes.md"), "name": "notes.md", "change": "changed"}]))
        self.assertEqual((executed["state"], executed["exit_code"], executed["title"]), ("failed", 1, "npm test"))
        self.assertEqual((failed["state"], failed["reason"]), ("failed", "no such file"))
        self.assertIn("said", said)
        self.assertEqual(self.ask("steps", step=executed["step"])["step"]["output"], "1 failed")

    def test_what_its_tools_changed_in_files(self):
        """As it says it, for each use of a tool by itself, wherever the file is."""
        notes, elsewhere = self.work / "notes.md", self.root / "elsewhere.txt"

        def use(own, call, _stopped):
            notes.write_text("two", encoding="utf-8")
            own.did(told("1", "edit", "Edit notes.md", [notes], changes=[{"path": str(notes), "before": "one", "after": "two"}, {"path": str(notes), "before": "a", "after": "b"}]))
            call(asked("/notes.md", "write", text="three"))
            own.did(told("2", "edit", "Write elsewhere.txt", [elsewhere], changes=[{"path": str(elsewhere), "before": None, "after": "new"}]))
            own.did(told("3", "edit", "Edit none.md", [self.work / "none.md"], failed="no such file", changes=[{"path": "none.md", "before": "x", "after": "y"}]))
            own.did(told("4", "edit", "Edit notes.md", [notes]))

        self.by_itself(use)
        self.say("go")
        self.settled(self.ada)
        for _ in range(2):
            edited, written, new, failed, unsaid = self.one()["steps"]
            self.assertEqual(["file_changes" in one for one in (failed, unsaid)], [False, False])
            first, by_program, second = ([(file["name"], file.get("excerpt"), *(side and side["text"] for side in (file["before"], file["after"])))
                                          for file in self.ask("file_changes", **{name: str(value) for name, value in one["file_changes"].items()})["files"]] for one in (edited, written, new))
            self.assertEqual((first, by_program), ([("notes.md", True, "one", "two"), ("notes.md", True, "a", "b")], [("notes.md", None, "two", "three")]))
            self.assertEqual(second, [(elsewhere.as_posix(), True, None, "new")])
            self.service.close_life("ada")
            self.ada = self.service.life("ada")

    def test_it_was_not_allowed(self):
        self.enters(self.ada, "terminal", WITHDRAW, participant=PERSON_THERE, object=TERMINAL, content={"program": "execute"})

        def use(own, _call, _stopped):
            own.permit(told("1", "execute", "npm install", input={"command": "npm install"}), [{"optionId": "yes", "name": "Yes", "kind": "allow_once"}], 0.2)

        self.by_itself(use)
        self.say("go")
        self.settled(self.ada)
        [step] = self.one()["steps"]
        self.assertEqual(step["state"], "unanswered")
        self.assertRegex(step["asked"], rf"^{TERMINAL}#\d+$")


class WordsTests(unittest.TestCase):
    def test_every_program_that_a_model_can_call_has_a_name(self):
        """What the App, the Agent and the files offer is a step of some kind for the frontends (`harness.words.PROGRAMS`)."""
        offered = {(name.split(".")[0], name.rpartition(".")[2]) for name, program in natives().items() if getattr(program, "parameters", None) is not None}
        offered |= {(name.split(".")[1] if name.split(".")[1] in PROGRAMS else "agent", name.rpartition(".")[2])
                    for name, program in natives([INITIAL_AGENT]).items() if name.startswith("Agent.") and getattr(program, "parameters", None) is not None}
        offered |= {("file", name) for name in (*WorkDirectory.FILE_PROGRAMS, *WorkDirectory.DIRECTORY_PROGRAMS)}
        missing = {(component.lower(), program) for component, program in offered if program not in PROGRAMS.get(component.lower(), {})}
        # The nodes write to a context, a tool of a model is written down, a conversation asks whom it is with, and somebody who waits is read as what contains that.
        self.assertEqual({one for one in missing if not one[1].startswith(("model_", "inside")) and one[0] != "admission" and not (one[0] == "agent" and one[1] in context.PROGRAMS)}, set())
        self.assertLessEqual({verb for programs in PROGRAMS.values() for _, verb, _ in programs.values()} | {verb for _, verb in OWN_TOOLS.values()}, set(WORDS["step"]))
        self.assertLessEqual({kind for programs in PROGRAMS.values() for kind, _, _ in programs.values()} | {kind for kind, _ in OWN_TOOLS.values()}, set(KINDS))


class InProgressTests(StepsCase):
    def test_while_an_external_agent_goes_on(self):
        """The last thing it did was by a tool of its own, which has no path and no program."""
        reached, go_on, before = threading.Event(), threading.Event(), []
        self.addCleanup(go_on.set)

        def use(own, call, _stopped):
            before.append(self.ada.chats.version)
            own.did(told("1", "read", "Read notes.md", [self.work / "notes.md"], output="one"))
            reached.set()
            go_on.wait(30)
            call(asked("/Agent/memory", "create", text="noted"))

        self.by_itself(use)
        self.say("go")
        self.assertTrue(reached.wait(30))
        self.assertGreater(self.ada.chats.version, before[0])  # whoever follows the conversation is told of each step
        live = self.ask("chat")["live"]
        work = self.one()
        self.assertEqual((live["work"], live["made"], work["state"], work["ended"]), (work["work"], 1, "in progress", None))
        [first] = work["steps"]
        go_on.set()
        self.settled(self.ada)
        self.assertIsNone(self.ask("chat")["live"])
        more = self.one(work=work["work"], after=first["step"])
        self.assertEqual(([self.names(one) for one in more["steps"]], more["after"], more["state"]), (["create"], first["step"], "done"))
        self.assertEqual(self.one()["steps"][0], first)

    def test_that_it_works_is_known_while_the_world_is_held(self):
        """Else whoever follows a conversation is told of a short wake only when it is over."""
        reached, go_on, busy = threading.Event(), threading.Event(), []
        self.addCleanup(go_on.set)

        def use(_own, _call, _stopped):
            reached.set()
            go_on.wait(30)

        self.by_itself(use)
        self.say("go")
        self.assertTrue(reached.wait(30))
        with self.ada._world_lock:
            looks = threading.Thread(target=lambda: busy.append(self.ada.world_chat.busy("main")), daemon=True)
            looks.start()
            looks.join(5)
            self.assertEqual(busy, [True])

    def test_a_command_goes_on_after_the_wake(self):
        """The work is over once what it has executed is and that was looked at."""
        there = self.root / "go"
        waits = python(f"import os,time; [time.sleep(0.05) for _ in iter(lambda: os.path.exists(r'{there}'), True)]")
        self.does([asked(TERMINAL, "execute", command=waits)], then=[sends("It is there")])
        self.say("go")
        self.assertTrue(until(lambda: self.works() and self.ask("chat")["live"] is None))
        work = self.one()
        self.assertEqual((work["state"], work["steps"][0]["state"]), ("in progress", "in progress"))
        self.does([asked("/Agent/memory", "create", text="noted")], then=[sends("It is there")])
        self.say("and this")
        self.assertTrue(until(lambda: len(self.works()) == 2 and self.works()[1]["state"] == "done"))
        self.settled(self.ada)
        since = max(int(one["step"].partition(".")[0]) for work in self.works() for one in work["steps"]) + 1
        there.write_text("", encoding="utf-8")
        self.assertTrue(until(lambda: self.works()[0]["state"] == "done" and len(self.works()[0]["steps"]) == 2, 30))
        self.settled(self.ada)
        [again] = self.works(record=since)  # what follows from it is added to it, although something else was done since
        self.assertEqual((again["work"], again["steps"][0]["exit_code"]), (work["work"], 0))

    def test_it_is_stopped(self):
        reached = threading.Event()

        def use(own, _call, stopped):
            own.did(told("1", "read", "Read notes.md", [self.work / "notes.md"], output="one"))
            reached.set()
            stopped.wait(30)

        self.by_itself(use)
        self.say("go")
        self.assertTrue(reached.wait(30))
        self.ask("stop")
        self.settled(self.ada)
        work = self.one()
        self.assertEqual((work["state"], len(work["steps"]), work.get("reason")), ("stopped", 1, None))  # it says no more than that it was stopped


class StoredWorldTests(StepsCase):
    def test_what_was_done_with_an_earlier_version(self):
        """Its records are of the present form once the world is, and are read as those of today."""
        for version in STORED[1:]:
            with self.subTest(version):
                identity = Identity(f"of-{version}")
                lay(identity, version)
                life = self.life(identity.id)
                self.settled(life)
                steps = [step for work in life.steps.works("main", whole=True)["works"] for step in work["steps"]]
                self.assertEqual([(one["program"], one["state"]) for one in steps], [("send", "done"), ("create", "done"), ("create", "done")])
                self.assertEqual([life.steps.step(one["step"])["step"] for one in steps], [one["step"] for one in steps])


del WorkspaceCase

if __name__ == "__main__":
    unittest.main()
