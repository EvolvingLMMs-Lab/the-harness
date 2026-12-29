"""Moments of an agent are those in its world, and the platform they are on is one timeline for all participants of the host
(harness_agent.runtime.world_moments): what an Agent sends is written there, and what the others do there comes into its world. A real
`Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import ast
import json
import threading
import unittest
from pathlib import Path
from unittest import mock

from said import words
from test_life_exchange import ExchangeCase, conversation, on_host
from test_life_world import until  # noqa: I001 - it finds the packages

from harness_agent import host
from harness_agent.app import AGENT, exchanged
from harness_agent.memory.state import Identity
from harness_agent.places.moments import MomentsStore
from harness_agent.runtime import life_component, world_moments
from harness_agent.runtime.who import USER
from harness_agent.runtime.world_moments import MOMENTS
from world_entries import given, not_by_the_agent

ROOT = Path(__file__).resolve().parents[1]


class MomentsCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.platform = self.service.exchange.moments.store()

    def person(self, op, **body):
        """The person at the frontend does something by the route."""
        return host.api["moments"](self.server, {"_write": True, "op": op, **body})

    def page(self):
        """What the page of the person shows."""
        return host.api["moments"](self.server, {"viewer": "owner"})["moments"]

    def came(self, life, id):
        """The path of a post of another participant, once it is in the world."""
        path = f"{MOMENTS}/harness:{id}"
        self.assertTrue(until(lambda: path.rpartition("/")[2] in self.names(life, MOMENTS)))
        return path

    def inside(self, life, path):
        """Who made which comment, and who likes a post."""
        read = self.call(life, MOMENTS, "read", post=path)
        return ([(one["by"], words(one["content"])) for one in read["comments"]], [one["by"] for one in read["likes"]])

    def all_taken(self, *lives):
        """These have taken all that came to them: nothing more happens in their worlds."""
        for life in lives:
            last = None
            while last != (last := self.records(life, limit=1, latest_first=True)[0].number):
                self.assertTrue(life.moments.missed.over(20))
                self.settled(life)

    def sent(self, life, program, **arguments):
        path = self.call(life, MOMENTS, program, **arguments)
        message = self.settled_message(life, path)
        self.assertEqual(message["state"], "sent", message.get("reason"))
        return path


class OutTests(MomentsCase):
    def test_a_post_of_an_agent(self):
        written = world_moments.threading.Event()
        self.addCleanup(written.set)
        publish = self.platform.publish
        self.platform.publish = lambda *a, **k: (written.wait(20), publish(*a, **k))[1]
        path = self.call(self.ada, MOMENTS, "send", content={"text": "sunny"})
        self.assertEqual((path, self.content(self.ada, path)["state"], self.page()), (f"{MOMENTS}/1", "sending", []))
        written.set()
        self.assertEqual(self.settled_message(self.ada, path)["state"], "sent")
        post, = self.page()
        self.assertEqual((post["author_id"], post["author_name"], post["text"]), ("ada", self.ada.identity.name, "sunny"))
        self.assertEqual(self.content(self.ada, path)["id"], post["id"])
        there = self.content(self.bo, self.came(self.bo, post["id"]))
        self.assertEqual((there["by"], words(there["content"]), there["state"]), (on_host("ada"), "sunny", "received"))
        self.all_taken(self.ada, self.bo)
        self.assertEqual((self.names(self.ada, MOMENTS), len(self.names(self.bo, MOMENTS))), (["1"], 1))

    def test_what_is_sent_twice_is_there_once(self):
        for kind in ("post", "comment", "like"):
            performer = self.ada._world_performers["moments", kind][0]
            self.ada.register_outside("moments", kind, lambda request, performer=performer: (performer(request), performer(request))[1])
        mine = self.sent(self.ada, "send", content={"text": "once"})
        self.sent(self.ada, "comment", post=mine, content={"text": "well"})
        self.sent(self.ada, "like", post=mine)
        post, = self.page()
        self.assertEqual(([one["text"] for one in post["comments"]], post["likes"]), (["well"], ["ada"]))
        path = self.came(self.bo, post["id"])
        self.all_taken(self.ada, self.bo)
        self.assertEqual(self.names(self.bo, MOMENTS), [path.rpartition("/")[2]])
        self.assertEqual(self.inside(self.bo, path), ([(on_host("ada"), "well")], [on_host("ada")]))
        self.assertEqual(self.names(self.ada, mine), ["1", "like"])
        self.sent(self.ada, "send", content={"text": "once"})  # which is another one
        self.assertEqual(len(self.page()), 2)

    def test_what_the_program_says_it_takes(self):
        """Of a post a text, blocks with pictures and links, and named fields with these; of a comment a text. It says nothing of a field `about`, as the chat and the group chat have one."""
        (self.ada.identity.world_directory / "cat.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(32))
        (self.ada.identity.world_directory / "cat.txt").write_bytes(b"a cat")
        said, picture, link, file = ({"type": "text", "text": "a block"}, *({"type": "resource_link", "uri": uri, "name": uri} for uri in ("/cat.png", "https://example.com/", "/cat.txt")))
        for content, media in (("a text", []), ({"text": "a field"}, []), ([said, picture, link], ["image", "link"]), ({"blocks": [said, picture]}, ["image"])):
            with self.subTest(content):
                mine = self.sent(self.ada, "send", content=content)
                self.assertEqual([one["kind"] for one in self.page()[0]["media"]], media)
        for content in ("a text", {"text": "a field"}):
            self.sent(self.ada, "comment", post=mine, content=content)
        programs = {path: self.ada.world.programs(self.ada.world.resolve(path), parameters=True) for path in (MOMENTS, "/App/group_chat", "/App/chat")}
        says = {(path, program): '"about"' in programs[path][program]["content"]["about"] for path, program in (
            (MOMENTS, "send"), (MOMENTS, "comment"), ("/App/group_chat", "send"), ("/App/chat", "send"))}
        self.assertEqual([one for one, about in says.items() if about], [("/App/group_chat", "send"), ("/App/chat", "send")])
        there = len(self.page())
        for program, content, reason in (("send", {"text": "x", "about": mine}, "does not take about"), ("send", [said, file], "'/cat.txt', text/plain"),
                                         ("comment", [said, picture], "does not take media")):
            with self.subTest(reason):
                message = self.settled_message(self.ada, self.call(self.ada, MOMENTS, program, content=content, **({"post": mine} if program == "comment" else {})))
                self.assertEqual((message["state"], len(self.page())), ("not sent", there))
                self.assertIn(reason, message["reason"])

    def test_a_comment_right_after_the_post(self):
        """Both are asked for before either is sent."""
        mine = self.call(self.ada, MOMENTS, "send", content={"text": "one"})
        comment = self.call(self.ada, MOMENTS, "comment", post=mine, content={"text": "two"})
        self.assertEqual(self.settled_message(self.ada, comment)["state"], "sent")
        self.assertEqual([one["text"] for one in self.page()[0]["comments"]], ["two"])

    def test_what_the_platform_does_not_take(self):
        id = self.person("publish", text="hi")["moment_id"]
        theirs = self.came(self.ada, id)
        with mock.patch.object(self.platform, "_write_unlocked", side_effect=OSError("the disk is full")):
            asked = [(self.call(self.ada, MOMENTS, "send", content={"text": "x"}), "the disk is full"),
                     (self.call(self.ada, MOMENTS, "comment", post=theirs, content={"text": "x"}), "the disk is full"),
                     (self.call(self.ada, MOMENTS, "like", post=theirs), "the disk is full")]
            for path, _ in asked:
                self.settled_message(self.ada, path)
        failed = asked[0][0]
        asked += [(self.call(self.ada, MOMENTS, "send", content=content), reason) for content, reason in (
            ({"text": " "}, "non-empty"), ({"text": "x" * 4001}, "4000"), ({"text": "x", "mood": "fine"}, "mood"))]
        asked.append((self.call(self.ada, MOMENTS, "comment", post=failed, content={"text": "x"}), "was not sent"))
        self.person("delete", moment_id=id)
        asked.append((self.call(self.ada, MOMENTS, "comment", post=theirs, content={"text": "x"}), "not found"))
        for path, reason in asked:
            with self.subTest(reason):
                message = self.settled_message(self.ada, path)
                self.assertEqual(message["state"], "not sent")
                self.assertIn(reason, message["reason"])
        self.assertEqual(self.page(), [])
        self.all_taken(self.bo)


class InTests(MomentsCase):
    def test_a_post_of_the_person_and_what_an_agent_does_with_it(self):
        id = self.person("publish", text="tea?")["moment_id"]
        in_ada, in_bo = self.came(self.ada, id), self.came(self.bo, id)
        for life, path in ((self.ada, in_ada), (self.bo, in_bo)):
            self.assertEqual((self.content(life, path)["by"], words(self.content(life, path)["content"])), (on_host(USER), "tea?"))
        self.sent(self.bo, "comment", post=in_bo, content={"text": "yes"})
        self.sent(self.bo, "like", post=in_bo)
        self.assertTrue(until(lambda: len(self.names(self.ada, in_ada)) == 2))
        self.assertEqual(self.inside(self.ada, in_ada), ([(on_host("bo"), "yes")], [on_host("bo")]))
        post, = self.page()
        self.assertEqual(([(one["author_id"], one["text"]) for one in post["comments"]], post["likes"]), ([("bo", "yes")], ["bo"]))
        self.all_taken(self.bo)
        self.assertEqual(self.names(self.bo, in_bo), ["1", "like"])

    def test_what_others_do_with_a_post_of_an_agent(self):
        mine = self.sent(self.ada, "send", content={"text": "mine"})
        id = self.page()[0]["id"]
        busy = threading.Event()
        self.addCleanup(busy.set)
        self.ada.in_turn(lambda: busy.wait(20))  # it gets to none of these before all of them are done
        self.person("comment", moment_id=id, text="nice")
        for _ in range(2):  # liked, no longer, and again
            self.person("like", moment_id=id)
            self.person("like", moment_id=id, liked=False)
        busy.set()
        self.sent(self.bo, "comment", post=self.came(self.bo, id), content={"text": "indeed"})
        self.assertTrue(until(lambda: len(self.names(self.ada, mine)) == 3))
        self.all_taken(self.ada)
        self.assertEqual(self.inside(self.ada, mine), ([(on_host(USER), "nice"), (on_host("bo"), "indeed")], [on_host(USER)]))
        self.assertEqual(self.names(self.ada, MOMENTS), ["1"])

    def test_others_answer_before_the_agent_knows_that_its_post_was_sent(self):
        publish = self.platform.publish

        def answered_at_once(*a, **k):
            result = publish(*a, **k)
            self.person("comment", moment_id=result["moment_id"], text="first!")
            self.assertTrue(until(lambda: self.names(self.ada, f"{MOMENTS}/1") == ["1"]))
            self.assertEqual(self.content(self.ada, f"{MOMENTS}/1")["state"], "sending")
            return result

        self.platform.publish = answered_at_once
        mine = self.sent(self.ada, "send", content={"text": "mine"})
        self.assertEqual(self.inside(self.ada, mine)[0], [(on_host(USER), "first!")])

    def test_a_picture_comes_with_the_post(self):
        picture = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
        id = self.person("publish", text="look", media=[{"kind": "image", "uri": picture}, {"kind": "link", "uri": "https://example.org/a"}])["moment_id"]
        path = self.came(self.ada, id)
        self.assertEqual(self.content(self.ada, path)["content"]["blocks"], [
            {"type": "text", "text": "look"},
            {"type": "resource_link", "uri": f"{path}/attachment-1", "name": f"{id}-0.gif", "mimeType": "image/gif", "size": 42},
            {"type": "resource_link", "uri": "https://example.org/a", "name": "https://example.org/a"}])
        there = self.call(self.ada, f"{path}/attachment-1", "read")
        self.assertEqual((there["type"], there["mimeType"], there["data"]), ("image", "image/gif", picture.partition(",")[2]))

    def test_the_same_programs_whoever_it_is_from(self):
        def programs(author, do):
            self.all_taken(self.ada)
            before = self.records(self.ada)[-1].number
            do()
            id = self.page()[0]["id"]
            self.came(self.ada, id)
            self.all_taken(self.ada)
            found = [(one.path, one.program, given(one), one.result, [(change.how, change.path) for change in one.changed])
                     for one in not_by_the_agent(self.records(self.ada)) if one.number > before and one.path.startswith("/App")]
            self.assertGreaterEqual(len(found), 2)
            shown = json.dumps(found, sort_keys=True)
            self.assertIn(author, shown)
            created = json.dumps(self.page()[0]["created_at"])
            return shown.replace(id, "ID").replace(created, "TIME").replace(f'"{author}"', '"ACCOUNT"')

        by_person = programs(USER, lambda: self.person("publish", text="same"))
        self.assertEqual(by_person, programs("bo", lambda: self.sent(self.bo, "send", content={"text": "same"})))

    def test_both_sides_name_each_participant_once(self):
        moments = self.service.exchange.moments
        accounts = [USER, "owner", "ada", "bo"]
        authors = [moments._author(account) for account in accounts]
        self.assertEqual(authors[0], "owner")
        self.assertEqual(authors[2:], accounts[2:])
        self.assertEqual(len(set(authors)), 4)
        self.assertEqual([moments._participant(author) for author in authors], [on_host(account) for account in accounts])

    def test_from_a_post_to_the_chat_with_who_it_is_from(self):
        self.sent(self.bo, "send", content={"text": "moving out"})
        self.came(self.ada, self.page()[0]["id"])
        participant = self.call(self.ada, MOMENTS, "read")["posts"][0]["by"]
        message = self.call(self.ada, "/App/chat", "send", participant=participant, content={"text": "need a hand?"})
        self.assertEqual(self.settled_message(self.ada, message)["state"], "sent")
        self.assertEqual(self.texts(self.bo, "ada"), ["need a hand?"])
        self.assertEqual(self.content(self.bo, f"{conversation('ada')}/1")["by"], on_host("ada"))


class CatchingUpTests(MomentsCase):
    def test_an_agent_that_was_not_running(self):
        known = self.person("publish", text="before")["moment_id"]
        in_bo = self.came(self.bo, known)
        self.person("comment", moment_id=known, text="seen")
        self.sent(self.bo, "comment", post=in_bo, content={"text": "mine"})
        self.sent(self.bo, "like", post=in_bo)
        own = self.sent(self.bo, "send", content={"text": "bo's"})
        self.assertTrue(until(lambda: len(self.names(self.bo, in_bo)) == 3))
        self.service.close_life("bo")
        self.person("comment", moment_id=known, text="missed")
        self.person("like", moment_id=known)
        self.person("comment", moment_id=self.page()[0]["id"], text="to bo")
        new = self.person("publish", text="new")["moment_id"]
        self.sent(self.ada, "comment", post=self.came(self.ada, new), content={"text": "ada's"})
        for _ in range(2):  # and once more, when nothing was missed
            bo = self.service.life("bo")
            in_new = self.came(bo, new)
            self.assertTrue(until(lambda: self.names(bo, own) and self.names(bo, in_new)))
            self.all_taken(bo)
            self.assertEqual(self.names(bo, MOMENTS), [f"harness:{known}", "2", f"harness:{new}"])
            comments, likes = self.inside(bo, in_bo)
            mine = {"object": f"/{AGENT}"}
            self.assertCountEqual(comments, [(on_host(USER), "seen"), (mine, "mine"), (on_host(USER), "missed")])
            self.assertEqual(likes, [mine, on_host(USER)])
            self.assertEqual(self.inside(bo, own), ([(on_host(USER), "to bo")], []))
            self.assertEqual(self.inside(bo, in_new), ([(on_host("ada"), "ada's")], []))
            self.service.close_life("bo")

    def test_no_more_than_the_last_ones(self):
        self.service.close_life("bo")
        self.platform._clock = lambda: 1000.0  # so that it is the order that counts
        old = self.person("publish", text="old")["moment_id"]
        for number in range(8):
            self.person("publish", text=str(number))
        self.person("comment", moment_id=old, text="late")
        with mock.patch.object(life_component, "AT_MOST", 5):
            bo = self.service.life("bo")
            self.came(bo, self.page()[0]["id"])
            self.all_taken(bo)
        found = {words(self.content(bo, f"{MOMENTS}/{name}")["content"]): self.names(bo, f"{MOMENTS}/{name}") for name in self.names(bo, MOMENTS)}
        self.assertEqual(found, {"old": ["1"], "5": [], "6": [], "7": []})  # with the comment, five
        self.assertEqual([words(post["content"]) for post in self.call(bo, MOMENTS, "read")["posts"]], ["old", "5", "6", "7"])
        # A post that was left out comes, with all that is in it, once something is done with it.
        left = next(post["id"] for post in self.page() if post["text"] == "1")
        self.person("like", moment_id=left)
        came = self.came(bo, left)
        self.all_taken(bo)
        self.assertEqual(self.inside(bo, came), ([], [on_host(USER)]))

    def test_what_comes_meanwhile_does_not_wait_for_all_of_them(self):
        self.service.close_life("bo")
        for number in range(6):
            self.person("publish", text=str(number))
        enter, message = world_moments.Moments._enter, exchanged("chat", "message", participant=on_host("ada"), content={"text": "hi"})
        meanwhile = []

        def enter_and_send(moments, life, one):
            if life.identity.id == "bo" and not meanwhile:
                meanwhile.append(life.world_event(message))
            enter(moments, life, one)

        with mock.patch.object(world_moments.Moments, "_enter", enter_and_send):
            bo = self.service.life("bo")
            self.assertTrue(until(lambda: len(self.names(bo, MOMENTS)) == 6))
        came = [one.arguments["kind"] for one in self.records(bo) if (one.path, one.program) in ((MOMENTS, "receive"), ("/App/chat", "receive")) and one.arguments["kind"] != "named"]
        self.assertEqual(came, ["post", "message"] + ["post"] * 5)

    def test_a_world_begun_anew_gets_it_from_the_platform(self):
        mine = self.sent(self.ada, "send", content={"text": "mine"})
        self.sent(self.ada, "comment", post=mine, content={"text": "my own"})
        self.sent(self.ada, "like", post=mine)
        self.person("comment", moment_id=self.page()[0]["id"], text="nice")
        self.assertTrue(until(lambda: len(self.names(self.ada, mine)) == 3))
        self.service.close_life("ada")
        (self.ada.identity.world_storage / "world.db").write_bytes(b"not a database" * 100)
        ada = self.service.life("ada")
        path = self.came(ada, self.page()[0]["id"])
        self.all_taken(ada)
        self.assertEqual(self.content(ada, path)["by"], on_host("ada"))
        self.assertEqual(self.inside(ada, path), ([(on_host("ada"), "my own"), (on_host(USER), "nice")], [on_host("ada")]))
        self.person("comment", moment_id=self.page()[0]["id"], text="more")
        self.assertTrue(until(lambda: len(self.inside(ada, path)[0]) == 3))
        self.assertEqual(len(self.names(ada, MOMENTS)), 1)

    def test_a_new_agent_gets_what_is_there(self):
        id = self.person("publish", text="welcome")["moment_id"]
        Identity("cy")
        self.assertEqual(words(self.content(self.service.life("cy"), self.came(self.service.life("cy"), id))["content"]), "welcome")


class PlatformTests(MomentsCase):
    def test_it_tells_where_it_writes(self):
        told = []
        store = MomentsStore(self.root / "apart", on_new=lambda kind, post, one: told.append((kind, post["text"], one)))
        id = store.publish("ada", text="hi", moment_id="m1")["moment_id"]
        store.publish("ada", text="hi", moment_id="m1")
        comment = store.comment("bo", id, "yes", comment_id="c1")["comment"]
        store.comment("bo", id, "yes", comment_id="c1")
        store.like("bo", id)
        store.like("bo", id)
        store.like("bo", id, liked=False)
        store.mark_read("bo", [id])
        store.delete("bo", id, comment_id="c1")
        self.assertEqual(told, [("post", "hi", None), ("comment", "hi", comment), ("like", "hi", "bo")])
        for again in (lambda: store.publish("bo", text="hi", moment_id="m1"),
                      lambda: (store.comment("ada", id, "a", comment_id="c2"), store.comment("bo", id, "b", comment_id="c2"))):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                again()

    def test_nothing_waits_for_a_time(self):
        for module in (world_moments, __import__("harness_agent.places.moments", fromlist=["_"])):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                self.assertNotIsInstance(node, ast.While)
                self.assertNotIn(getattr(node, "attr", None), ("sleep", "wait", "Timer", "Thread", "Event", "Condition"))

    def test_the_way_from_a_post_to_the_chat_has_no_operation_of_its_own(self):
        gone = "open" + "_dm"
        for folder in ("packages", "src", "tests", "docs/src", "changes", "tools"):
            for file in (ROOT / folder).rglob("*"):
                if file.suffix in (".py", ".js", ".mjs", ".md", ".mdx", ".toml", ".html") and "node_modules" not in file.parts:
                    self.assertNotIn(gone, file.read_text(encoding="utf-8", errors="replace"), file)


if __name__ == "__main__":
    unittest.main()
