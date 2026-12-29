"""The person and other agents are the same kind of participant: what an agent does from its own world on the board of tasks of another and in a branch of a conversation, and what the person and an agent
may do with the rooms and the files of the Commons. A real `Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import ast
import contextlib
import inspect
import io
import textwrap
import threading
import time
import unittest
from unittest import mock

from said import words
from test_life_exchange import ExchangeCase, conversation, on_host
from test_life_world import until
from world_entries import not_by_the_agent

from harness.sdk import Problem
from harness_agent import host
from harness_agent.app.consent import CONSENTING
from harness_agent.memory.state import Identity
from harness_agent.places import commons
from harness_agent.places.commons import CommonsAccessError
from harness_agent.runtime import life_feeds
from harness_agent.runtime.life_calendar import AGENT_ITSELF
from harness_agent.runtime.life_tasks import TASKS
from harness_agent.runtime.world_exchange import USER

ME = {"object": "/Agent"}


class BoardCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.quiet()

    def quiet(self):
        for life in (self.ada, self.bo):
            self.settled(life)

    def create(self, life, **given):
        return self.call(life, TASKS, "create", **given)

    def person(self, kind, agent="ada", **given):
        return self.post(identity=agent, component="tasks", kind=kind, **given)

    def read(self, life, path):
        return self.call(life, TASKS, "read", task=path)

    def of_text(self, life, text):
        """The paths of the tasks with this text."""
        return [path for number in self.names(life, TASKS) if self.content(life, path := f"{TASKS}/{number}")["text"].startswith(text)]

    def arrives(self, life, text):
        self.assertTrue(until(lambda: self.of_text(life, text)), text)
        path, = self.of_text(life, text)
        return path

    def sent(self, life, path):
        self.assertTrue(until(lambda: self.content(life, path)["sent"]["state"] != "sending"))
        return self.content(life, path)["sent"]

    def is_now(self, life, path, state):
        self.assertTrue(until(lambda: self.read(life, path)["state"] == state), f"{state}: {self.read(life, path)}")
        return self.read(life, path)


class TaskTests(BoardCase):
    def test_an_agent_creates_a_task_on_the_board_of_another(self):
        def executed(create):
            last, before = self.ada._last_execution(), self.of_text(self.ada, "draw a cat")
            create()
            self.assertTrue(until(lambda: len(self.of_text(self.ada, "draw a cat")) > len(before)))
            path = self.of_text(self.ada, "draw a cat")[-1]
            self.quiet()
            found = [(one.path.replace(path, "MADE"), one.program, [(change.how, change.path.replace(path, "MADE")) for change in one.changed])
                     for one in not_by_the_agent(self.records(self.ada, after=last)) if one.path.startswith("/App")]
            return found, self.content(self.ada, path)["creator"]

        by_bo, creator = executed(lambda: self.create(self.bo, text="draw a cat", board=on_host("ada")))
        self.assertEqual(creator, on_host("bo"))
        by_person, creator = executed(lambda: self.person("create", content={"text": "draw a cat"}, id="1"))
        self.assertEqual(creator, on_host(USER))
        self.assertGreaterEqual(len(by_bo), 3)
        self.assertEqual(by_bo, by_person)

    def test_what_is_here_of_a_task_that_is_there(self):
        go, event = threading.Event(), self.service.exchange.event
        self.addCleanup(go.set)
        self.service.exchange.event = lambda *a, **k: (go.wait(20), event(*a, **k))[1]
        mine = self.create(self.bo, text="draw a cat", board=on_host("ada"), assigned_to=on_host("ada"), target="/App/chat",
                           attached={"name": "prize", "content": {"ink": 1}})
        self.assertEqual((self.content(self.bo, mine)["sent"], self.read(self.bo, mine)["state"]), ({"kind": "create", "state": "sending"}, "sending"))
        go.set()
        self.assertEqual(self.sent(self.bo, mine), {"kind": "create", "state": "sent"})
        there = self.arrives(self.ada, "draw a cat")
        self.assertEqual((self.content(self.ada, there)["assigned_to"], self.names(self.ada, there)), (ME, ["target"]))
        told = self.is_now(self.bo, mine, "open")
        self.assertEqual(self.of_text(self.bo, "draw a cat"), [mine])  # and it is no other one
        self.assertEqual({name: told[name] for name in ("creator", "assigned_to", "target")}, {"creator": ME, "assigned_to": on_host("ada"), "target": None})
        self.assertEqual({name: told["board"][name] for name in ("participant", "task", "target")}, {"participant": on_host("ada"), "task": there, "target": "/App/chat"})
        self.assertEqual(self.names(self.bo, mine), [])  # a path of that world is no link here
        self.assertIn({"task": mine, "text": "draw a cat", "creator": ME, "state": "open", "board": on_host("ada")}, self.call(self.bo, TASKS, "read")["tasks"])

    def test_what_the_board_refuses_was_not_done(self):
        for given, reason in (({"board": on_host("nobody")}, "'nobody'"), ({"board": on_host(USER)}, "'@user'"), ({"board": {"platform": "mail", "account": "eve"}}, "'mail'"),
                              ({"board": on_host("ada"), "target": "/nothing"}, "no object '/nothing'")):
            with self.subTest(given):
                mine = self.create(self.bo, text="a", **given)
                sent = self.sent(self.bo, mine)
                self.assertEqual((sent["state"], self.read(self.bo, mine)["state"]), ("not sent",) * 2)
                self.assertIn(reason, sent["reason"])
        own = self.create(self.bo, text="mine", board=on_host("bo"))
        self.assertEqual((self.read(self.bo, own)["state"], "board" in self.content(self.bo, own)), ("open", False))

    def test_one_that_all_can_claim_is_claimed_delivered_and_accepted(self):
        for number, create in enumerate((lambda text: self.create(self.ada, text=text), lambda text: self.person("create", content={"text": text}))):
            with self.subTest(number):
                text = f"a pen {number}"
                create(text)
                there, here = self.arrives(self.ada, text), self.arrives(self.bo, text)
                creator = self.content(self.ada, there)["creator"]
                self.assertEqual(self.content(self.bo, here)["creator"], on_host("ada") if number == 0 else on_host(USER))
                self.assertEqual(self.call(self.bo, TASKS, "claim", task=here), here)
                claimed = self.is_now(self.bo, here, "claimed")
                self.assertEqual((claimed["claim"]["participant"], self.content(self.ada, there)["claim"]["participant"]), (ME, on_host("bo")))

                delivery = self.create(self.bo, delivers=here, text=f"done {number}")
                acceptance = self.arrives(self.ada, f"done {number}")
                self.assertEqual({name: self.content(self.ada, acceptance)[name] for name in ("creator", "assigned_to", "delivers")},
                                 {"creator": on_host("bo"), "assigned_to": creator, "delivers": there})
                self.assertTrue(until(lambda: (self.read(self.bo, here)["delivery"] or {}).get("task") == delivery))
                if number == 0:
                    self.call(self.ada, TASKS, "claim", task=acceptance)
                else:
                    self.assertTrue(self.person("claim", object=acceptance)["entered"])
                self.assertEqual(self.read(self.ada, there)["state"], "completed")
                self.is_now(self.bo, here, "completed")
                self.is_now(self.bo, delivery, "completed")

    def test_who_created_it_does_not_accept_and_then_accepts(self):
        """The same as on a board of its own: a task whose target is the one to accept."""
        mine = self.create(self.bo, text="a pen", board=on_host("ada"))
        there = self.arrives(self.ada, "a pen")
        self.is_now(self.bo, mine, "open")
        self.call(self.ada, TASKS, "claim", task=there)
        self.is_now(self.bo, mine, "claimed")
        self.create(self.ada, delivers=there, text="done")
        acceptance = self.arrives(self.bo, "done")
        self.assertEqual({name: self.content(self.bo, acceptance)[name] for name in ("creator", "assigned_to", "delivers")},
                         {"creator": on_host("ada"), "assigned_to": ME, "delivers": mine})
        self.create(self.bo, text="no ink", target=acceptance, assigned_to=on_host("ada"))
        answer = self.arrives(self.ada, "no ink")
        self.assertEqual((self.content(self.ada, there)["delivery"]["returned"], self.content(self.ada, answer)["assigned_to"]), (answer, ME))
        self.create(self.ada, delivers=there, text="again")
        self.call(self.bo, TASKS, "claim", task=self.arrives(self.bo, "again"))
        self.assertTrue(until(lambda: self.read(self.ada, there)["state"] == "completed"))
        self.is_now(self.bo, mine, "completed")

    def test_two_claim_it_at_the_same_time(self):
        there = self.create(self.ada, text="a pen")
        here, answers = self.arrives(self.bo, "a pen"), []
        person = threading.Thread(target=lambda: answers.append(self.person("claim", object=there)))
        with self.ada._world_lock:  # both have come before one of them is looked at
            person.start()
            self.call(self.bo, TASKS, "claim", task=here)
            until(lambda: self.ada.inbox.qsize() > 1, 2)
        person.join(30)
        sent = self.sent(self.bo, here)
        by = self.content(self.ada, there)["claim"]["participant"]
        self.assertEqual(sorted([answers[0]["entered"], sent["state"] == "sent"]), [False, True])
        self.assertEqual(by, on_host(USER) if answers[0]["entered"] else on_host("bo"))
        self.assertIn("claimed", sent.get("reason") or answers[0]["reason"])
        self.assertTrue(until(lambda: (self.read(self.bo, here)["claim"] or {}).get("participant") == (ME if by == on_host("bo") else by)))

    def test_only_what_concerns_it_and_on_no_other_board(self):
        carol = self.service.life(Identity("carol").id)
        self.create(self.ada, text="for bo", assigned_to=on_host("bo"))
        self.create(self.ada, text="for carol", assigned_to=on_host("carol"))
        self.create(self.ada, text="for all")
        here = self.arrives(self.bo, "for all")
        self.arrives(self.bo, "for bo"), self.arrives(carol, "for carol"), self.arrives(carol, "for all")
        for life in (self.ada, self.bo, carol):
            self.settled(life)
        self.assertEqual((self.of_text(self.bo, "for carol"), self.of_text(carol, "for bo")), ([], []))
        for life in (self.bo, carol):  # nor what the App suggests to the other
            boards = [(self.content(life, f"{TASKS}/{number}").get("board") or {}).get("participant") for number in self.names(life, TASKS)]
            self.assertEqual(boards, [None] * 3 + [on_host("ada")] * 2)
        self.assertEqual(len(self.of_text(self.ada, "for all")), 1)
        shown = next(row for row in host.api["tasks"](self.server, {"identity": ["bo"]})["tasks"] if row["id"] == here)
        self.assertEqual((shown["by"], shown["state"], shown["claimable"]), ("harness:ada", "open", False))
        refused = self.person("claim", "bo", object=here)
        self.assertFalse(refused["entered"])
        self.assertIn("'harness:ada', and is claimed there", refused["reason"])

    def test_who_was_away_is_told_when_it_is_back(self):
        before = self.create(self.ada, text="before")
        here = self.arrives(self.bo, "before")
        self.service.close_life("bo")
        self.create(self.ada, text="meanwhile")
        self.assertTrue(self.person("claim", object=before)["entered"])
        self.bo = self.service.life("bo")
        self.arrives(self.bo, "meanwhile")
        self.assertEqual(self.is_now(self.bo, here, "claimed")["claim"]["participant"], on_host(USER))
        last = len(self.names(self.bo, TASKS))
        self.service.close_life("bo")
        self.bo = self.service.life("bo")
        self.quiet()
        self.assertEqual(len(self.names(self.bo, TASKS)), last)

    def test_what_is_sent_to_a_world_that_is_stopped_is_there_once_it_goes_on(self):
        self.ada.pause()
        mine = self.create(self.bo, text="later", board=on_host("ada"))
        self.assertEqual(self.sent(self.bo, mine)["state"], "sent")
        self.assertEqual(self.of_text(self.ada, "later"), [])
        self.ada.resume()
        self.is_now(self.bo, mine, "open")
        self.assertEqual(self.of_text(self.bo, "later"), [mine])

    def test_in_a_world_that_takes_the_place_of_one_that_cannot_be_read(self):
        there = self.create(self.ada, text="a pen")
        here = self.arrives(self.bo, "a pen")
        mine = self.create(self.bo, text="a cat", board=on_host("ada"))
        self.is_now(self.bo, mine, "open")
        self.quiet()
        self.service.close_life("bo")
        (self.bo.identity.world_storage / "world.db").write_bytes(b"not a database" * 999)
        self.assertTrue(self.person("claim", object=there)["entered"])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.bo = self.service.life("bo")
        self.assertNotIn("tasks are only in", said.getvalue())
        self.is_now(self.bo, here, "claimed")
        self.call(self.ada, TASKS, "claim", task=self.arrives(self.ada, "a cat"))
        self.is_now(self.bo, mine, "claimed")
        self.assertEqual((self.of_text(self.bo, "a pen"), self.of_text(self.bo, "a cat")), ([here], [mine]))

    def test_a_task_that_appears_later_is_told_when_it_appears(self):
        appears = time.time() + 4
        self.create(self.ada, text="soon", appears=appears)
        self.quiet()
        if time.time() < appears:
            self.assertEqual(self.of_text(self.bo, "soon"), [])
        self.is_now(self.bo, self.arrives(self.bo, "soon"), "open")
        self.assertGreaterEqual(time.time(), appears)

    def test_the_agent_is_told_once_of_what_others_did(self):
        """What it did itself comes back to it as `sent`, and not a second time."""
        def told():
            self.quiet()
            return [(value["kind"], value["object"]) for one in self.records(self.bo, program="tick") for event in one.arguments["events"]
                    if isinstance(value := event["value"], dict) and value.get("component") == "tasks"]

        mine = self.create(self.bo, text="a cat", board=on_host("ada"))
        self.is_now(self.bo, mine, "open")
        self.create(self.ada, text="a pen")
        here = self.arrives(self.bo, "a pen")
        self.call(self.bo, TASKS, "claim", task=here)
        self.is_now(self.bo, here, "claimed")
        self.assertTrue(self.person("claim", object=self.arrives(self.ada, "a cat"))["entered"])
        self.is_now(self.bo, mine, "claimed")
        self.assertEqual(told(), [("sent", mine), ("create", here), ("sent", here), ("told", mine)])


class BranchTests(ExchangeCase):
    def branch(self, life, account):
        name, = [name for name in self.names(life, "/App/chat") if name.startswith(conversation(account).rpartition("/")[2] + ":")]
        return f"/App/chat/{name}"

    def said(self, life, path):
        return [words(self.content(life, f"{path}/{name}")["content"]) for name in self.names(life, path) if name.isdigit()]

    def test_two_agents_talk_in_a_branch(self):
        self.becomes(self.bo, self.send(self.bo, "ada", "what do you think?"), "sent")
        self.becomes(self.ada, self.send(self.ada, "bo", "of what?"), "sent")
        sent = self.call(self.ada, "/App/chat", "send", participant=on_host("bo"), content="of the cat", object=f"{conversation('bo')}/1")
        self.becomes(self.ada, sent, "sent")
        here, there = self.branch(self.ada, "bo"), self.branch(self.bo, "ada")
        self.assertEqual(sent, f"{here}/1")
        self.assertEqual((self.said(self.bo, there), self.said(self.bo, conversation("ada"))), (["of the cat"], ["what do you think?", "of what?"]))
        shown = self.call(self.bo, there, "read")
        self.assertEqual([words(one["content"]) for one in shown["messages"]], ["what do you think?", "of the cat"])
        self.assertEqual(shown["branched_from"]["message"], f"{conversation('ada')}/1")

        for life, path, text in ((self.bo, there, "it is a dog"), (self.ada, here, "oh"), (self.bo, there, "yes")):  # who began it and who did not
            self.becomes(life, self.call(life, path, "send", content=text), "sent")
        said = ["of the cat", "it is a dog", "oh", "yes"]
        self.assertEqual((self.said(self.ada, here), self.said(self.bo, there)), (said, said))

        again = self.call(self.bo, "/App/chat", "send", participant=on_host("ada"), content="and this?", object=f"{there}/3")  # from one in the branch
        self.becomes(self.bo, again, "sent")
        texts = [[words(one["content"]) for one in self.call(life, path, "read")["messages"]] for life, path in (
            (self.bo, again.rpartition("/")[0]), (self.ada, next(f"/App/chat/{name}" for name in self.names(self.ada, "/App/chat")
                                                                   if ":" in name and self.said(self.ada, f"/App/chat/{name}") == ["and this?"])))]
        self.assertEqual(texts, [["what do you think?", "of the cat", "it is a dog", "oh", "and this?"]] * 2)

    def test_from_a_message_that_is_not_there(self):
        self.service.close_life("bo")
        lost = self.send(self.ada, "bo", "hello?")
        self.becomes(self.ada, lost, "not sent")
        self.bo = self.service.life("bo")
        sent = self.call(self.ada, "/App/chat", "send", participant=on_host("bo"), content="are you there?", object=lost)
        self.assertIn("not known there", self.becomes(self.ada, sent, "not sent")["reason"])
        self.assertEqual({name: self.said(self.bo, f"/App/chat/{name}") for name in self.names(self.bo, "/App/chat")}, {"harness:@user": [], "harness:ada": []})  # no branch began, and nothing came


class CommonsCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.space = self.service.get_commons()

    def page(self, **body):
        return host.commons(self.server, body)

    def refused(self, what, code="forbidden"):
        with self.assertRaises(Problem) as error:
            what()
        self.assertEqual(error.exception.code, code)


class RoomTests(CommonsCase):
    def test_who_is_not_in_a_room_that_another_created(self):
        self.space.create_room("peers", "Peers", creator_id="ada", members=["ada"])
        self.space.post_message("peers", "secret", sender_id="ada", sender_name="Ada")
        self.assertNotIn("peers", [room["id"] for room in self.page()["rooms"]])
        for who in ("owner", "bo"):
            with self.subTest(who):
                self.assertNotIn("peers", [room["id"] for room in self.space.list_rooms(actor_id=who)])
                for change in (lambda: self.space.room_info("peers", actor_id=who), lambda: self.space.read_room("peers", actor_id=who),
                               lambda: self.space.rename_room("peers", "x", actor_id=who), lambda: self.space.delete_room("peers", actor_id=who),
                               lambda: self.space.add_room_member("peers", who, actor_id=who), lambda: self.space.remove_room_member("peers", "ada", actor_id=who),
                               lambda: self.space.create_room("peers", creator_id=who, members=[who])):
                    with self.assertRaises(CommonsAccessError):
                        change()
        for action, more in (("room_info", {}), ("rename_room", {"title": "x"}), ("delete_room", {}), ("add_room_member", {"member_id": "owner"}),
                             ("remove_room_member", {"member_id": "ada"}), ("send", {"text": "hi"})):
            with self.subTest(action):  # and what a request says of who it is from changes nothing
                self.refused(lambda: self.page(action=action, room="peers", actor_id="ada", **more))
        self.space.add_room_member("peers", "owner", actor_id="ada")
        self.assertEqual([message["text"] for message in self.page(room="peers")["messages"]], ["secret"])
        self.refused(lambda: self.page(action="rename_room", room="peers", title="x"))

    def test_the_person_manages_what_it_created(self):
        made = self.page(action="create_room", room="tea", members=["ada"])
        self.assertEqual((made["can_manage"], made["room"]["creator"], made["members"]), (True, "owner", ["owner", "ada"]))
        self.assertEqual(self.page(action="add_room_member", room="tea", member_id="bo")["members"], ["owner", "ada", "bo"])
        self.assertEqual(self.page(action="remove_room_member", room="tea", member_id="ada")["members"], ["owner", "bo"])
        self.assertEqual(self.page(action="rename_room", room="tea", title="Tea")["room"]["title"], "Tea")
        self.assertEqual(self.page(action="delete_room", room="tea")["deleted"], "tea")

    def test_nobody_created_the_lounge(self):
        def of(who):
            return self.space.room_info("lounge", actor_id=who)

        self.assertEqual(of("owner"), of("ada"))
        self.assertEqual((of("owner")["creator"], of("owner")["can_manage"]), (None, False))
        for who in ("owner", "ada"):
            with self.assertRaises(CommonsAccessError):
                self.space.rename_room("lounge", "x", actor_id=who)
            self.space.remove_room_member("lounge", who, actor_id=who)
            self.assertFalse(self.space.has_member("lounge", who))
            self.space.add_room_member("lounge", who, actor_id=who)
            self.assertTrue(self.space.has_member("lounge", who))

    def test_the_file_of_an_earlier_version_and_a_log_without_a_room(self):
        root = self.root / "earlier"
        (root / "rooms").mkdir(parents=True)
        (root / "rooms.json").write_text('{"lounge": {"title": "Lounge", "creator": "owner"}, "tea": {"title": "Tea", "creator": "owner"}}', encoding="utf-8")
        (root / "rooms" / "found.jsonl").write_text("", encoding="utf-8")
        for _ in range(2):  # and once it was written again
            space = commons.CommonsSpace(root)
            self.addCleanup(space.close)
            self.assertEqual({room["id"]: room["creator"] for room in space.list_rooms(actor_id="owner")}, {"lounge": None, "tea": "owner", "found": None})
            space.rename_room("tea", "Tea", actor_id="owner")

    def test_who_it_is_has_to_be_said(self):
        for method, given in (("create_room", ("a",)), ("room_info", ("lounge",)), ("add_room_member", ("lounge", "a")), ("remove_room_member", ("lounge", "a")),
                              ("rename_room", ("lounge", "a")), ("delete_room", ("a",))):
            with self.subTest(method), self.assertRaises(TypeError):
                getattr(self.space, method)(*given)
        with self.assertRaises(ValueError):
            self.space.create_room("a", creator_id="")


class FileTests(CommonsCase):
    def test_only_who_wrote_a_file_deletes_it(self):
        self.space.write_file("ada.md", "x", sender_id="ada", sender_name="Ada")
        self.page(action="write_file", path="mine.md", content="x")
        self.refused(lambda: self.page(action="delete_file", path="ada.md"))
        for who, path in (("bo", "ada.md"), ("ada", "mine.md")):
            with self.assertRaises(CommonsAccessError):
                self.space.delete_file(path, sender_id=who, sender_name=who)
        self.assertEqual({file["path"] for file in self.space.list_files()}, {"ada.md", "mine.md"})
        self.assertEqual(self.page(action="delete_file", path="mine.md")["removed"], "mine.md")
        self.assertEqual(self.space.delete_file("ada.md", sender_id="ada", sender_name="Ada")["removed"], "ada.md")


class MomentsTests(ExchangeCase):
    def test_who_a_request_says_it_is_from_changes_nothing(self):
        def act(op, **body):
            return host.api["moments"](self.server, {"op": op, "actor_id": "ada", **body})

        store = self.service.exchange.moments.store()
        of_ada = store.publish("ada", text="mine")["moment"]["id"]
        made = act("publish", text="as ada")["moment"]
        self.assertEqual(made["author_id"], "owner")
        act("like", moment_id=of_ada)
        act("comment", moment_id=of_ada, text="hi")
        post = store.get_moment(of_ada)
        self.assertEqual((post["likes"], [one["author_id"] for one in post["comments"]]), (["owner"], ["owner"]))
        for refused in ({"moment_id": of_ada}, {"moment_id": store.publish("bo", text="another")["moment"]["id"]}):
            with self.assertRaises(Problem):
                act("delete", **refused)
        self.assertIsNotNone(store.get_moment(of_ada))
        unread = store.list_moments(viewer="ada")["unread_count"]
        act("mark_read", moment_ids=[made["id"]])
        self.assertEqual(store.list_moments(viewer="ada")["unread_count"], unread)
        self.assertEqual(host.api["moments"](self.server, {"viewer": "ada"})["unread_count"], store.list_moments(viewer="owner")["unread_count"])
        self.assertTrue(act("delete", moment_id=made["id"])["ok"])  # and what is the person's own is


class SourceTests(ExchangeCase):
    def test_nothing_is_decided_by_whether_it_is_the_person(self):
        """No comparison in the Commons, in the route to it, or in what lies between the worlds and the outside is with the person, but where a frontend is shown who somebody is."""
        shows = {"life_chat.py", "life_consent.py"}  # which message is the person's own, and what of theirs did not enter
        sources = {"commons.py": inspect.getsource(commons), "host.commons": inspect.getsource(host.commons)}
        sources |= {file.name: file.read_text(encoding="utf-8") for file in (commons.Path(life_feeds.__file__).parent).glob("*.py") if file.name not in shows}
        for name, source in sources.items():
            for node in ast.walk(ast.parse(textwrap.dedent(source))):
                if isinstance(node, ast.Compare):
                    for part in ast.walk(node):
                        self.assertFalse(isinstance(part, ast.Constant) and part.value in ("owner", USER) or isinstance(part, ast.Name) and part.id in ("PERSON", "USER"),
                                         f"{name}:{node.lineno}")

    def test_whose_sources_may_be_on_this_computer(self):
        trusted = self.ada.feeds._trusted
        self.assertEqual([trusted(one) for one in (AGENT_ITSELF, on_host(USER), on_host("bo"))], [True, True, False])
        occurred = self.service.exchange.consent(USER, "ada", "/App/browser", CONSENTING, {"add": [on_host("bo")], "remove": [on_host(USER)]})
        self.assertTrue(occurred.entered, occurred.reason)
        self.assertEqual([trusted(one) for one in (AGENT_ITSELF, on_host(USER), on_host("bo"))], [True, False, True])
        fetch = mock.create_autospec(lambda url, *, trusted=True: None, side_effect=ValueError("no"))
        self.ada.feeds._fetcher = fetch
        with mock.patch.object(life_feeds.feeds.FeedWatch, "_default_fetch", fetch):
            host.api["feeds"](self.server, {"identity": "ada", "scope": "personal", "action": "subscribe", "url": "http://localhost/feed"})
        self.assertEqual(fetch.mock_calls[0], mock.call("http://localhost/feed", trusted=False))


if __name__ == "__main__":
    unittest.main()
