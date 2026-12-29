"""What the frontends show of the Agent, its behavior tree, its blackboard and its memory; what a new agent begins with; what it is called; and
what earlier versions left in the folder of an identity. The model is a `StandIn`; the lives, the service and the routes are the real ones."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import unittest
from unittest import mock

from test_life_agent import CHAT, AgentCase  # first: it finds the packages
from test_life_world import until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.agent import Reply
from harness_agent.agent.behavior_tree import STEPS
from harness_agent.agent.memory import LOOKED_AT
from harness_agent.memory.state import Identity
from harness_agent.runtime.world_exchange import USER
from harness_agent.world import Model, WorldError
from harness_agent.world.programs import ExecutionTree, Own, shortened
from test_world_agent_wake import cause_in
from world_entries import asked

GONE = ("tree", "state", "learned", "access", "summary", "optimize", "approvals", "steer", "queue", "commands", "skill_sources", "compact", "context",
        "worktree", "new_chat", "react", "own")
ON_HOST = {"platform": "harness", "account": USER}


def tree_of(shown):
    return [(row["node"].removeprefix("/Agent/behavior_tree"), row["kind"], (row.get("action") or {}).get("kind")) for row in shown["nodes"]]


class PagesTests(AgentCase):
    def test_the_behavior_tree(self):
        Identity("cy")
        with mock.patch.object(Model, "begin", return_value=None):  # nothing grows from what a new world has to begin with
            cy = self.service.life("cy")
            self.settled(cy)
        still = self.everything(self.ada)
        shown = self.ask("behavior_tree")
        self.assertEqual(tree_of(shown)[0], ("/1", "Selector", None))
        self.assertEqual(tree_of(shown)[-1][1:], ("leaf", "wake"))
        first = self.ask("behavior_tree", identity="cy")
        self.assertEqual(tree_of(first), [("/1", "Selector", None), ("/1/2", "leaf", "nothing"), ("/1/1", "leaf", "wake")])
        self.assertEqual([one["item"] for one in first["nodes"][2]["condition"]], ["cause"])
        self.assertEqual(self.everything(self.ada), still)

        # The thresholds are as they are now, not as they were written last.
        written = self.content(cy, "/Agent/behavior_tree/1/1")
        # The loop looks at the clock each second. It is not to meanwhile, or the time that others wait for is reached too: tomorrow's tasks would be there, and wake the model.
        with cy._world_lock, mock.patch.object(cy.world, "_clock", lambda: written["computed_until"] + 60 * 86400.0):
            later = self.ask("behavior_tree", identity="cy")["nodes"][2]["condition"][0]["threshold"]
        self.assertGreater(later, written["condition"][0]["threshold"])
        self.assertEqual(self.content(cy, "/Agent/behavior_tree/1/1"), written)

    def test_it_grows_and_changes_with_a_message(self):
        before = self.ask("behavior_tree")
        self.ada.given_ask.answer = lambda context, _call, _stopped: Reply([asked("/Agent/memory", "create", text="they said hello")] if all(entry["from"] == "node" for entry in context) else [])
        self.say("hello")
        self.settled(self.ada)
        after = self.ask("behavior_tree")
        self.assertGreater(len(after["nodes"]), len(before["nodes"]))
        grown = next(row for row in after["nodes"] if row["node"] not in {one["node"] for one in before["nodes"]})
        self.assertEqual((grown["kind"], grown["action"], [one["item"]["what"] for one in grown["condition"]]), (
            "leaf", {"kind": "call"} | asked("/Agent/memory", "create", text="they said hello"), ["external event chat/message"]))
        self.assertNotEqual(*(shown["nodes"][-1]["condition"][0]["threshold"] for shown in (before, after)))

    def test_what_was_learned_how_often_it_was_triggered_and_how_the_tree_changed(self):
        first = self.ask("behavior_tree")
        self.ada.given_ask.answer = lambda context, _call, _stopped: Reply([asked("/Agent/memory", "create", text="they said hello")] if all(entry["from"] == "node" for entry in context) else [])
        self.say("hello")
        self.settled(self.ada)
        still = self.everything(self.ada)
        shown, was = self.ask("behavior_tree"), {one["node"]: one for one in first["nodes"]}
        changes = self.ask("behavior_tree_changes")["changes"]
        new = [one["node"] for one in shown["nodes"] if one["node"] not in was]
        self.assertTrue(new)
        for one in shown["nodes"]:
            suffix = one["node"].removeprefix("/Agent/behavior_tree")
            self.assertEqual(one["learned"], suffix not in ("", "/1", "/1/1", "/1/2", "/2"), one["node"])
            self.assertEqual(one["triggers"], len([row for row in self.ask("memory", node=one["node"], limit=100)["records"]]), one["node"])
            self.assertNotIn("running", one)
        self.assertGreater(sum(one["triggers"] for one in shown["nodes"]), sum(one["triggers"] for one in first["nodes"]))
        self.assertEqual((changes[0]["program"], changes[0]["nodes"]), ("grow", new))
        self.assertEqual((changes[-1]["program"], set(changes[-1]["nodes"])), ("plant", {one["node"] for one in shown["nodes"] if not one["learned"]}))
        self.assertTrue(all(one["nodes"] for one in changes))  # not that nothing grew
        self.assertEqual([one["number"] for one in changes], sorted((one["number"] for one in changes), reverse=True))
        page = self.ask("behavior_tree_changes", limit=["1"])
        self.assertEqual((page["changes"], page["before"]), (changes[:1], changes[0]["number"]))
        self.assertEqual(self.ask("behavior_tree_changes", before=str(page["before"]))["changes"], changes[1:])
        with self.assertRaises(Problem):
            self.ask("behavior_tree_changes", limit="many")
        self.assertEqual(self.everything(self.ada), still)

    def test_a_node_is_running_until_what_it_led_to_is_over(self):
        begun, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def waits(_context, _call, _stopped):
            begun.set()
            go.wait(60)
            return Reply()

        self.ada.given_ask.answer = waits
        self.say("hello")
        self.assertTrue(begun.wait(60))
        running = [one for one in self.ask("behavior_tree")["nodes"] if one.get("running")]
        self.assertEqual([one["action"]["kind"] for one in running], ["wake"])
        go.set()
        self.settled(self.ada)
        self.assertFalse([one for one in self.ask("behavior_tree")["nodes"] if "running" in one])

    def test_the_blackboard(self):
        self.say("hello")
        self.settled(self.ada)
        still = self.everything(self.ada)
        shown, kept = self.ask("blackboard"), self.content(self.ada, "/Agent/blackboard")
        self.assertEqual(shown["items"], kept["items"])
        self.assertIn("clock", [one["what"] for one in shown["items"]])
        came, clock = shown["items"][0], next(one for one in shown["items"] if one["what"] == "clock")
        self.assertEqual((came["what"], set(came), set(clock)), ("external event chat/message", {"what", "object", "value", "id"}, {"what", "object", "value"}))
        self.assertEqual(self.everything(self.ada), still)

    def test_the_memory(self):
        self.ada.given_ask.answer = lambda context, _call, _stopped: Reply([asked("/Agent/memory", "create", text="The Red umbrella")] if all(entry["from"] == "node" for entry in context) else [])
        self.say("hello")
        self.settled(self.ada)
        still, ticks = self.everything(self.ada), len(self.records(self.ada, program="tick"))
        shown = self.ask("memory")
        self.assertEqual([row["time"] for row in shown["records"]], sorted((row["time"] for row in shown["records"]), reverse=True))
        of_trigger = next(row for row in shown["records"] if row.get("cause", {}).get("what") == "external event chat/message" and row["result"].get("executed"))
        self.assertTrue(of_trigger["node"].startswith("/Agent/behavior_tree/1/"))
        self.assertEqual([call["program"] for call in of_trigger["result"]["calls"]], ["create"])
        self.assertIn("The Red umbrella", [row.get("text") for row in self.ask("memory", text=["red UMBRELLA"])["records"]])
        self.assertEqual(self.ask("memory", text="no such words")["records"], [])
        one = self.ask("memory", limit=["1"])
        self.assertEqual(one["records"], shown["records"][:1])
        self.assertEqual(self.ask("memory", limit=1, before=str(one["before"]))["records"], shown["records"][1:2])
        for wrong in ({"limit": "many"}, {"limit": 1000}):
            with self.subTest(wrong), self.assertRaises(Problem):
                self.ask("memory", **wrong)
        self.assertEqual((self.everything(self.ada), len(self.records(self.ada, program="tick"))), (still, ticks))

    def test_what_it_remembered_apart_from_what_it_went_through(self):
        self.ada.given_ask.answer = lambda context, _call, _stopped: Reply([asked("/Agent/memory", "create", text="The Red umbrella")] if all(entry["from"] == "node" for entry in context) else [])
        self.say("hello")
        self.settled(self.ada)
        remembered, triggers = (self.ask("memory", kind=kind, limit=100)["records"] for kind in ("text", "trigger"))
        self.assertTrue(remembered and triggers)
        self.assertTrue(all("text" in one and "node" not in one for one in remembered))
        self.assertTrue(all("node" in one and "text" not in one for one in triggers))
        self.assertEqual(len(remembered) + len(triggers), len(self.ask("memory", limit=100)["records"]))
        still, one = self.everything(self.ada), next(one for one in remembered if one["text"] == "The Red umbrella")
        made_in = self.ask("memory", record=one["record"])["made_in"]
        self.assertEqual({name: made_in[name] for name in ("record", "node", "time")}, {name: found[name] for found in triggers if found["record"] == made_in["record"] for name in ("record", "node", "time")})
        self.assertIn(one["record"], [call.get("result") for call in made_in["result"]["calls"]])
        self.assertNotIn("situation", made_in)
        for other in (triggers[0]["record"], "/Agent/memory/999"):
            self.assertIsNone(self.ask("memory", record=other)["made_in"])
        with self.assertRaises(Problem):
            self.ask("memory", kind="something")
        self.assertEqual(self.everything(self.ada), still)

    def test_a_record_names_objects_as_a_person_knows_them(self):
        self.ada.given_ask.answer = lambda context, _call, _stopped: Reply([asked("/Agent/memory", "create", text="They are called Alex")] if all(entry["from"] == "node" for entry in context) else [])
        self.say("My name is Alex\nand this is more")
        self.settled(self.ada)
        still, shown = self.everything(self.ada), self.ask("memory", kind="text", limit=100)
        one = next(one for one in shown["records"] if one["text"] == "They are called Alex")
        path = next(path for path in one["about"] if path.startswith(f"{CHAT}/"))
        told = shown["objects"][path]
        self.assertEqual({name: told[name] for name in ("text", "by", "chat", "path")}, {"text": "My name is Alex", "by": {"platform": "harness", "account": "@user"}, "chat": "main", "path": path})
        page = self.service.life("ada").world_chat.page("main")
        self.assertEqual(next(row["id"] for row in page["records"] if row["seq"] == told["seq"]), path)
        led = self.ask("memory", record=one["record"])
        self.assertEqual(led["objects"][led["made_in"]["cause"]["object"]], told)
        self.assertEqual(self.ada.world_chat.told([path, "/App/chat/nobody/1", "/no/file.md", "/App", ""]), {path: told})  # of what is not there there is nothing
        self.assertEqual(self.everything(self.ada), still)
        event = self.call(self.ada, "/App/calendar", "create", text="Weekly review\nin the office", time=self.ada.clock() + 86400)
        told = self.ada.world_chat.told([event, "/Agent/memory", CHAT])
        self.assertEqual({path: (one["text"], one["by"], "time" in one, "chat" in one) for path, one in told.items()}, {event: ("Weekly review", {"platform": "harness", "account": "ada"}, True, False)})

    def test_an_agent_that_did_not_begin_has_an_empty_memory(self):
        with mock.patch.object(type(self.ada), "_content_there", return_value=None):
            self.assertEqual(self.ask("memory"), {"identity": "ada", "records": [], "before": None, "objects": {}})

    def test_a_page_of_many_records_reads_only_these(self):
        for number in range(2000):
            self.call(self.ada, "/Agent/memory", "create", text=f"number {number}")
        self.settled(self.ada)
        read, execute = [], ExecutionTree.execute

        def counted(tree, cause, obj, name, *given):
            if name != "tick":  # the clock goes on meanwhile
                read.append(name)
            return execute(tree, cause, obj, name, *given)

        with mock.patch.object(ExecutionTree, "execute", counted):
            page = self.ask("memory", limit=20)
            self.assertEqual((len(page["records"]), len(read)), (20, 21))
            read.clear()
            self.assertEqual(len(self.ask("memory", limit=20, before=page["before"])["records"]), 20)
            self.assertEqual(len(read), 21)
            read.clear()
            self.ask("memory", text="no such words", limit=100)
            self.assertLessEqual(len(read), LOOKED_AT + 1)

    def test_what_reads_changes_nothing(self):
        still = self.everything(self.ada)
        for path, program, arguments in (("/Agent/memory", "create", {"text": "no"}), ("/Agent", "move", {"step": ".."}),
                                         ("/App/chat", "send", {"participant": ON_HOST, "content": {"text": "no"}})):
            with self.subTest(program), self.assertRaises(WorldError):
                self.ada.world_gives(path, program, **arguments)
        self.assertEqual(self.everything(self.ada), still)

    def test_without_a_world(self):
        with self.ada._world_lock:
            self.ada._drop_world()
        for route in ("behavior_tree", "blackboard", "memory"):
            with self.subTest(route), self.assertRaises(Problem) as refused:
                self.ask(route)
            self.assertEqual(refused.exception.code, "no_world")

    def test_the_routes_that_are_gone(self):
        self.assertEqual(set(GONE) & set(host.api), set())
        for action in ("new", "rename", "archive", "delete", "mode", "place"):
            with self.subTest(action), self.assertRaises(Problem):
                self.ask("chats", action=action, chat="main")


class BeginningTests(AgentCase):
    TEXT = "You are Cy.\n- Calm and exact."

    def begun_as(self, id, **given):
        host.api["identity"](self.server, {"action": "new", "id": id, **given})
        life = self.service.life(id)
        self.settled(life)
        return life

    def said_to(self, life, text="hello"):
        """What the model is given for a message. It breaks off then, so that no node grows that handles the next one."""
        life.given_ask.answer = mock.Mock(side_effect=RuntimeError("broken off"))
        life.given_ask.asked.clear()
        self.ask("say", identity=life.identity.id, text=text)
        self.settled(life)
        return next(context for context in life.given_ask.asked if "external event chat/message" in cause_in(context))

    def facts_for(self, life, *text):
        return next(entry["text"] for entry in self.said_to(life, *text) if entry["text"].startswith("This is a wake"))

    def test_a_text_is_the_first_record_and_in_the_context(self):
        life = self.begun_as("cy", name="Cy", text=self.TEXT)
        self.assertEqual(self.content(life, "/Agent/memory/1")["text"], self.TEXT)
        made = next(one for one in self.records(life, program="create") if one.path == "/Agent/memory")
        self.assertEqual(made.cause.program, "start")
        self.assertNotIn("first_record", self.content(life, "/Agent"))
        context = self.said_to(life)
        self.assertEqual({entry["from"] for entry in context}, {"node"})
        self.assertEqual(context[1]["text"], f"The record /Agent/memory/1 says:\n{self.TEXT}")
        written = {one.result for name in ("write_facts", "write_record", *STEPS, "write_cause") for one in self.records(life, program=name)}
        self.assertLessEqual({shortened(entry["text"]) for entry in context}, written)

    def test_without_a_text_there_is_nothing_more(self):
        life = self.begun_as("cy")
        self.assertEqual([row for row in self.ask("memory", identity="cy", limit=100)["records"] if "text" in row], [])
        self.assertEqual([call["program"] for call in self.ask("behavior_tree", identity="cy")["nodes"][-1]["action"]["before"]], ["write_facts", *STEPS, "write_cause"])
        self.assertNotIn("The record ", "\n".join(entry["text"] for entry in self.said_to(life)))

    def test_a_record_that_is_not_there_keeps_nobody_from_waking(self):
        life = self.begun_as("cy", text=self.TEXT)
        given_path = Own.given_path

        def gone(me, path):
            return given_path(me, "/nothing" if path == "/Agent/memory/1" else path)

        with mock.patch.object(Own, "given_path", gone):
            self.assertNotIn("The record ", "\n".join(entry["text"] for entry in self.said_to(life)))

    def test_what_it_is_called(self):
        life = self.begun_as("cy", name="Cy")
        self.assertIn("Participants call Agent by the name Cy.", self.facts_for(life).splitlines())
        ticks = len(self.records(life, program="tick"))
        host.api["identity"](self.server, {"action": "rename", "id": "cy", "name": "小赛"})
        self.assertTrue(until(lambda: self.content(life, CHAT)["accounts"]["harness"]["name"] == "小赛"))
        self.settled(life)
        self.assertEqual(self.content(life, CHAT)["accounts"], {"harness": {"account": "cy", "name": "小赛"}})
        self.assertEqual(len(self.records(life, program="tick")), ticks)  # nothing happened to another object
        named = [one for one in self.records(life, program="receive") if one.path == CHAT][-1]
        self.assertEqual((named.arguments["kind"], named.arguments["participant"]), ("named", {"platform": "harness", "account": "cy"}))
        facts = self.facts_for(life, "and now")
        self.assertIn("by the name 小赛.", facts)
        self.assertNotIn("Cy", facts)

        self.ask("pause", identity="cy")
        life.identity.rename("Later")
        self.ask("resume", identity="cy")
        self.assertIn("by the name Later.", self.facts_for(life, "again"))

    def test_a_name_is_there_once_and_not_empty(self):
        self.begun_as("cy", name="Cy")
        for given, code in (("", "name_empty"), ("  ", "name_empty"), ("a\nb", "name_long"), (Identity("ada").name.upper(), "name_taken")):
            with self.subTest(given), self.assertRaises(Problem) as refused:
                host.api["identity"](self.server, {"action": "rename", "id": "cy", "name": given})
            self.assertEqual(refused.exception.code, code)
            self.assertRegex(refused.exception.as_dict()["error_zh"], "[\u4e00-\u9fff]")
        self.assertEqual(Identity("cy").name, "Cy")
        host.api["identity"](self.server, {"action": "rename", "id": "cy", "name": "CY"})  # its own name, written otherwise
        self.assertEqual(Identity("cy").name, "CY")

    def test_a_world_whose_app_has_no_names(self):
        """As one that began before the chat had them."""
        life = self.begun_as("cy")
        with life._world_lock, life.world._changing():
            chat = life.world.resolve(CHAT)
            own = life.world.content(chat)
            for field in ("programs", "permissions"):
                del own[field]["accounts"]
            del own["accounts"]
            life.world._change(chat, own)
        self.assertNotIn("Participants call", self.facts_for(life))
        life.identity.rename("Cyan")
        self.assertIn("by the name Cyan.", self.facts_for(life))


class LeftOverTests(AgentCase):
    """The folder of an identity that earlier versions used. What of it comes into the world is in `test_life_earlier_files`; this is the rest."""

    MARK = "only an earlier version knew this"

    def left(self):
        folder = Identity("cy").directory
        for name in ("MEMORY.md", "memory/one.md", "memory/archive/two.md", "memory/.state.json", "tree/.git/HEAD", "tree/manifest.json",
                     "tree/.git/index.lock", "skills/fetch/SKILL.md", "skills/fetch/program.py", "sessions/main/events.jsonl", "sessions/main/state.json",
                     "sessions/chat-1/meta.json", "worktrees/chat-1/notes.txt", "worktrees/chat-2/.git", "intentions.json", "norms.json", "approvals.json",
                     "tree-stats.json", "novelty-state.json", "library/skills/fetch.py", "global-skill-approvals.json"):
            file = folder / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f"{self.MARK}: {name}", encoding="utf-8")
        db = sqlite3.connect(folder / "sessions" / "chats.db")
        db.execute("CREATE TABLE records (chat, seq, event, time, payload)")
        db.execute("CREATE TABLE migrated_legacy (chat, size, mtime_ns)")
        for chat, event in (("main", "commentary"), ("main", "task_step"), ("chat-1", "user")):
            db.execute("INSERT INTO records VALUES (?, 1, ?, 1.0, ?)", (chat, event, json.dumps({"event": event, "text": self.MARK})))
        db.commit()
        db.close()
        return folder

    @staticmethod
    def files(folder):
        """All but what a life writes."""
        return {str(name): hashlib.sha256(file.read_bytes()).hexdigest() for file in folder.rglob("*")
                if file.is_file() and (name := file.relative_to(folder)).parts[0] not in ("world", "usage", "life.json", ".life.lock", "life-state.json")}

    def test_it_is_shown_and_stays(self):
        folder = self.left()
        before = self.files(folder)
        life = self.service.life("cy")
        self.settled(life)
        life.given_ask.answer = lambda context, _call, _stopped: Reply(
            [asked(CHAT, "read", participant=ON_HOST), asked("/Agent/memory", "find")] if all(entry["from"] == "node" for entry in context) else [])
        self.ask("say", identity="cy", text="hello")
        self.settled(life)
        for route in ("life", "chats", "chat", "behavior_tree", "blackboard", "memory", "settings", "usage", "calendar", "tasks", "showcase", "places", "pulse"):
            self.ask(route, identity="cy")
        host.api["identities"](self.server, {})
        host.api["recover"](self.server, {"identity": "cy"})
        self.assertEqual(self.ask("worktrees", identity="cy")["worktrees"],
                         [{"name": name, "path": str(folder / "worktrees" / name)} for name in ("chat-1", "chat-2")])
        self.assertTrue(life.given_ask.asked)
        self.assertNotIn(self.MARK, json.dumps(life.given_ask.asked, ensure_ascii=False))
        self.assertNotIn(self.MARK, json.dumps(self.ask("memory", identity="cy")))
        self.service.close_life("cy")
        after = self.files(folder)
        self.assertEqual({name: after.get(name) for name in before}, before)

    def test_a_folder_without_any(self):
        self.assertEqual(self.ask("worktrees"), {"identity": "ada", "worktrees": []})


del AgentCase


if __name__ == "__main__":
    unittest.main()
