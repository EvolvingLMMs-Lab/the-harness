"""The showcase that the participants of a host share, and the ones in the worlds of its agents: what one publishes, comments or
removes reaches all the others. A real `Service` with a real `Life` for each agent; no model is asked."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import threading
import unittest
from unittest import mock

from test_life_exchange import ExchangeCase, on_host
from test_life_world import until

from harness.sdk import Problem
from harness_agent import host
from harness_agent.memory.state import Identity
from harness_agent.places.chats import MAIN
from harness_agent.places.showcase import LARGEST
from harness_agent.runtime import world_showcase
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_showcase import FROM_BEFORE, SHOWCASE
from harness_agent.runtime.world_exchange import USER

AGENT = {"object": "/Agent"}
PNG = b"\x89PNG\r\n\x1a\n\x00\xff"


class SharedCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.shared = self.service.exchange.showcase

    def tool(self, life, op, **given):
        try:
            return life._session(MAIN)._life_tools()["showcase"](op=op, **given)
        except ValueError as error:  # as the model is told
            return {"error": str(error)}

    def publish(self, life, title="Rain", content="# Rain\nIt rains.", **more):
        answer = self.tool(life, "publish", title=title, content=content, **more)
        self.assertNotIn("error", answer)
        return answer["item"]["id"]

    def route(self, identity="ada", **body):
        return json.loads(json.dumps(host.api["showcase"](self.server, {"identity": identity, **body})))

    def arrives(self, life, count=1):
        """The works that are in the world of a life, once there are so many."""
        self.assertTrue(until(lambda: len(life.showcase.rows()) >= count), life.showcase.rows())
        with life.showcase.delivering:
            return list(reversed(life.showcase.rows()))

    def comments(self, life, work, count=1):
        self.assertTrue(until(lambda: len(life.showcase.item(work)["comments"]) >= count))
        return [(one["by"], one["text"]) for one in life.showcase.item(work)["comments"]]


class AgentsTests(SharedCase):
    def test_a_work_and_a_comment_reach_the_other_agent(self):
        go, publish, states = threading.Event(), self.shared.publish, []
        self.addCleanup(go.set)
        self.shared.publish = lambda *a, **k: (go.wait(20), publish(*a, **k))[1]
        answer = {}
        asking = threading.Thread(target=lambda: answer.update(self.tool(self.ada, "publish", title="Rain", content="# Rain\nIt rains.", tags=["sky"])))
        asking.start()
        self.assertTrue(until(lambda: self.ada.showcase.rows()))
        states.append(self.ada.showcase.rows()[0]["state"])
        go.set()
        asking.join(20)
        states.append(answer["item"]["state"])
        self.assertEqual(states, ["publishing", "published"])
        path = answer["item"]["id"]
        self.assertEqual(self.content(self.ada, path)["publisher"], AGENT)
        self.assertEqual(self.records(self.ada, program="publish")[-1].cause.path, "/Agent")

        there, = self.arrives(self.bo)
        got = self.content(self.bo, there["id"])
        self.assertEqual({name: got[name] for name in ("title", "kind", "body", "name", "tags", "publisher", "state")},
                         {"title": "Rain", "kind": "markdown", "body": "# Rain\nIt rains.", "name": "Rain.md", "tags": ["sky"],
                          "publisher": on_host("ada"), "state": "published"})
        self.assertEqual(there["by"], "harness:ada")

        # The same is told once more.
        known = self.bo.showcase._known
        known |= {"seen": 0, "paths": {}}
        self.shared.deliver(self.bo)
        self.assertEqual((self.names(self.bo, SHOWCASE), list(known["paths"].values())), (["1"], [there["id"]]))

        comment = self.call(self.bo, SHOWCASE, "comment", work=there["id"], text="lovely")
        self.assertEqual(self.comments(self.ada, path), [("harness:bo", "lovely")])
        self.assertEqual(self.content(self.ada, f"{path}/1")["commenter"], on_host("bo"))
        self.assertTrue(until(lambda: self.content(self.bo, comment)["state"] == "sent"))
        self.call(self.ada, SHOWCASE, "comment", work=path, text="thanks")
        self.assertEqual(self.comments(self.bo, there["id"], 2), [("agent", "lovely"), ("harness:ada", "thanks")])
        self.assertEqual((self.names(self.ada, SHOWCASE), self.names(self.ada, path)), (["1"], ["1", "2"]))
        said = [row["op"] for row in self.ada.chats.read(MAIN) if row["event"] == "showcase"]
        self.assertEqual(said, ["publish", "comment"])

    def test_the_tool_lists_reads_replaces_and_removes(self):
        (self.ada.identity.workspace_dir() / "dot.png").write_bytes(PNG)
        path = self.publish(self.ada, "Dot", None, path="dot.png")
        there, = self.arrives(self.bo)
        self.assertEqual((there["kind"], there["mime"], there["size"]), ("image", "image/png", len(PNG)))
        got = self.tool(self.bo, "read", id=there["id"])["item"]
        self.assertEqual(got["content_b64"], "iVBORw0KGgoA/w==")
        self.assertNotIn("content", got)
        self.assertEqual([one["id"] for one in self.tool(self.ada, "list")["items"]], [path])
        self.assertEqual(self.records(self.ada, program="read")[-1].path, SHOWCASE)
        self.tool(self.ada, "publish", id=path, title="Dots", content="<b>two</b>", name="dots.html")
        self.assertTrue(until(lambda: self.bo.showcase.rows()[0]["title"] == "Dots"))
        self.assertEqual(self.tool(self.bo, "read", id="1")["item"]["content"], "<b>two</b>")
        self.assertEqual((self.names(self.ada, SHOWCASE), self.names(self.bo, SHOWCASE)), (["1"], ["1"]))
        for op, more in (("remove", {}), ("publish", {"title": "mine", "content": "x"})):
            self.assertIn("only who published", self.tool(self.bo, op, id=there["id"], **more)["error"])
        self.assertEqual(self.tool(self.ada, "remove", id=path), {"ok": True, "removed": path})
        self.assertTrue(until(lambda: not self.bo.showcase.rows()))
        self.assertEqual((self.ada.showcase.rows(), self.tool(self.ada, "list")), ([], {"items": []}))
        self.assertIn("no showcase item", self.tool(self.ada, "read", id=path)["error"])

    def test_a_file_that_is_the_work_goes_out_with_what_it_holds(self):
        file = self.ada.identity.workspace_dir() / "page.html"
        file.write_text("<p>hi</p>", encoding="utf-8")
        path = self.call(self.ada, SHOWCASE, "publish", title="Page", kind="html", object="/page.html")
        there, = self.arrives(self.bo)
        got = self.content(self.bo, there["id"])
        self.assertEqual((got["body"], got["name"], "object" in got), ("<p>hi</p>", "page.html", False))
        self.assertEqual(self.route(id=path)["item"]["content"], "<p>hi</p>")
        folder = self.call(self.ada, SHOWCASE, "publish", title="All", kind="file", object="/App/calendar")
        self.assertTrue(until(lambda: self.content(self.ada, folder)["state"] == "published"))
        self.assertEqual(self.arrives(self.bo, 2)[1]["name"], "calendar.json")

    def test_a_work_that_is_too_large(self):
        answer = self.tool(self.ada, "publish", title="Much", content="x" * (LARGEST + 1))
        self.assertIn(str(LARGEST), answer["error"])
        big = self.ada.identity.workspace_dir() / "big.bin"
        big.write_bytes(b"x" * (LARGEST + 1))
        self.assertIn(str(LARGEST), self.tool(self.ada, "publish", title="File", path="big.bin")["error"])
        for name in ("1", "2"):
            own = self.content(self.ada, f"{SHOWCASE}/{name}")
            self.assertEqual(own["state"], "not published")
            self.assertIn(str(LARGEST), own["reason"])
        self.settled(self.bo)
        self.assertEqual(self.names(self.bo, SHOWCASE), [])
        self.assertIn("not published", self.settled_comment(self.ada, f"{SHOWCASE}/1")["reason"])

    def settled_comment(self, life, work):
        path = self.call(life, SHOWCASE, "comment", work=work, text="hm")
        self.assertTrue(until(lambda: self.content(life, path)["state"] != "sending"))
        return self.content(life, path)


class PersonTests(SharedCase):
    def test_the_person_publishes_and_comments(self):
        made = self.route(action="publish", title="Tea", content="hot", name="tea.txt")["item"]
        self.assertEqual((made["by"], made["kind"], made["content"], made["comments"]), ("owner", "text", "hot", []))
        there, = self.arrives(self.bo)
        for life, path in ((self.ada, made["id"]), (self.bo, there["id"])):
            self.assertEqual(self.content(life, path)["publisher"], on_host(USER))
        self.assertEqual([one["text"] for one in self.route(action="comment", id=made["id"], text="with milk")["item"]["comments"]], ["with milk"])
        self.assertEqual(self.comments(self.bo, there["id"]), [("owner", "with milk")])
        self.assertEqual(self.content(self.bo, f"{there['id']}/1")["commenter"], on_host(USER))
        self.route(action="publish", id="1", title="Green tea", content="hotter")
        self.assertTrue(until(lambda: self.bo.showcase.rows()[0]["title"] == "Green tea"))
        self.route(action="remove", id=made["id"])
        self.assertEqual(self.route()["items"], [])
        self.assertTrue(until(lambda: not self.bo.showcase.rows()))

    def test_what_cannot_be_done(self):
        path = self.publish(self.ada)
        for body, code in (({"action": "remove", "id": path}, "bad_showcase"), ({"action": "comment", "id": path, "text": " "}, "bad_showcase"),
                           ({"action": "comment", "id": "9", "text": "x"}, "bad_showcase"), ({"action": "publish", "content": "x"}, "bad_showcase"),
                           ({"action": "publish", "title": "x", "content": "x" * (LARGEST + 1)}, "bad_showcase"), ({"action": "poke"}, "no_action"),
                           ({"id": "9"}, "no_item"), ({"id": f"{path}/1"}, "no_item"), ({"id": "/App/chat"}, "no_item")):
            with self.subTest(body.get("action"), id=body.get("id")), self.assertRaises(Problem) as refused:
                self.route(**body)
            self.assertEqual(refused.exception.code, code)
        self.assertEqual(self.names(self.ada, SHOWCASE), ["1"])

    def test_showing_it_reads_the_world_and_executes_nothing(self):
        path = self.publish(self.ada)
        only = self.ada.world_event({"component": "showcase", "kind": "work", "participant": on_host("eve"), "object": None,
                                     "content": {"title": "Only here", "kind": "poem", "body": "la"}}, wait=20)
        self.assertTrue(only.entered)
        self.settled(self.ada)
        still, last = self.disk(self.ada), self.ada._last_execution()
        self.ada.showcase._rows = None
        shown = self.route()["items"]
        self.assertEqual([(one["title"], one["by"], one["kind"], one["state"]) for one in shown],
                         [("Only here", "harness:eve", "poem", "published"), ("Rain", "agent", "markdown", "published")])
        self.assertEqual((self.route(id=path)["item"]["content"], self.route(id="2")["item"]["content"]), ("# Rain\nIt rains.", "la"))
        self.assertEqual((self.disk(self.ada), self.ada._last_execution()), (still, last))


class MissedTests(SharedCase):
    def test_who_was_away_gets_what_it_missed_once(self):
        first = self.publish(self.ada, "before")
        self.arrives(self.bo)
        self.service.close_life("bo")
        self.publish(self.ada, "while away")
        self.call(self.ada, SHOWCASE, "comment", work=first, text="hello?")
        self.route(action="publish", title="Tea", content="hot")
        self.route(action="comment", id="2", text="nice")
        self.assertTrue(until(lambda: self.content(self.ada, f"{first}/1")["state"] == "sent"))
        for _ in range(2):
            bo = self.service.life("bo")
            self.assertEqual([one["title"] for one in self.arrives(bo, 3)], ["before", "while away", "Tea"])
            self.assertEqual(self.comments(bo, "1") + self.comments(bo, "2"), [("harness:ada", "hello?"), ("owner", "nice")])
            self.settled(bo)
            self.assertEqual(self.names(bo, SHOWCASE), ["1", "2", "3"])
            self.service.close_life("bo")

    def test_only_the_last_of_many_and_what_they_are_on(self):
        self.arrives_at = self.publish(self.ada, "kept")
        self.arrives(self.bo)
        gone = self.publish(self.ada, "removed")
        self.arrives(self.bo, 2)
        self.service.close_life("bo")
        self.tool(self.ada, "remove", id=gone)
        self.tool(self.ada, "publish", id="1", title="kept and changed", content="x")
        old = self.publish(self.ada, "old")
        for number in range(3):
            self.publish(self.ada, f"new {number}")
        self.route(action="comment", id=old, text="still good")
        self.publish(self.ada, "last")
        with mock.patch.object(world_showcase, "MISSED", 2):
            bo = self.service.life("bo")
            self.assertTrue(until(lambda: "last" in [one["title"] for one in bo.showcase.rows()]))
        self.assertEqual([one["title"] for one in self.arrives(bo)], ["kept and changed", "old", "last"])

    def test_a_new_agent_gets_the_works_there_are(self):
        self.publish(self.ada)
        Identity("eve")
        self.assertEqual([(one["title"], one["by"]) for one in self.arrives(self.service.life("eve"))], [("Rain", "harness:ada")])

    def test_a_world_begun_anew(self):
        mine = self.publish(self.ada, "mine")
        theirs = self.route(action="publish", title="theirs", content="x")["item"]["id"]
        self.publish(self.bo, "of bo")
        self.arrives(self.ada, 3)
        self.route(action="comment", id=mine, text="good")
        self.call(self.ada, SHOWCASE, "comment", work=theirs, text="so-so")
        self.assertTrue(until(lambda: self.content(self.ada, f"{theirs}/1")["state"] == "sent"))
        with mock.patch.object(self.shared, "publish", side_effect=ValueError("closed today")), \
                mock.patch.object(self.shared, "comment", side_effect=ValueError("closed today")):
            self.assertIn("closed today", self.tool(self.ada, "publish", title="refused", content="y")["error"])
            left = self.call(self.ada, SHOWCASE, "comment", work=mine, text="unsaid")
            self.assertTrue(until(lambda: self.content(self.ada, left)["state"] == "not sent"))
        self.settled(self.bo)
        before = self.bo.showcase.rows()
        self.service.close_life("ada")
        (self.ada.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
        with contextlib.redirect_stdout(io.StringIO()):
            ada = self.service.life("ada")
            works = self.arrives(ada, 4)
        self.assertEqual(sorted((one["title"], one["by"]) for one in works),
                         [("mine", "agent"), ("of bo", "harness:bo"), ("refused", "agent"), ("theirs", "owner")])
        path = {one["title"]: one["id"] for one in works}
        self.assertTrue(until(lambda: self.content(ada, path["mine"])["state"] == "published"))
        self.assertTrue(until(lambda: self.content(ada, path["refused"])["state"] == "not published"))
        self.assertEqual(self.content(ada, path["refused"])["reason"], "closed today")
        self.assertEqual(self.comments(ada, path["mine"], 2), [("owner", "good"), ("agent", "unsaid")])
        self.assertEqual(self.comments(ada, path["theirs"]), [("agent", "so-so")])
        self.assertTrue(until(lambda: {one["state"] for one in ada.showcase.item(path["mine"])["comments"]} == {"received", "not sent"}))
        self.settled(self.bo)
        self.assertEqual(self.bo.showcase.rows(), before)  # nothing was published again
        self.tool(ada, "publish", id=path["mine"], title="mine still", content="z")
        self.assertTrue(until(lambda: "mine still" in [one["title"] for one in self.bo.showcase.rows()]))
        self.assertEqual(len(self.bo.showcase.rows()), len(before))


class BroughtOverTests(SharedCase):
    def old(self):
        """The showcase of ada, who is away, as earlier versions kept it. Gives its folder and what is in the index."""
        self.service.close_life("ada")
        old = self.ada.identity.directory / "showcase"
        (old / "items").mkdir(parents=True)
        (old / "items" / "s1-note.md").write_text("# old", encoding="utf-8")
        (old / "items" / "s2-dot.png").write_bytes(PNG)
        more = {"tags": [], "preview": "", "size": 5, "updated": 5}
        index = json.dumps([more | {"id": "s2", "title": "Dot", "summary": "", "name": "dot.png", "file": "s2-dot.png", "mime": "image/png", "kind": "image", "created": 9},
                            more | {"id": "s1", "title": "Note", "summary": "short", "name": "note.md", "file": "s1-note.md", "mime": "text/markdown", "kind": "markdown", "created": 2}])
        (old / "index.json").write_text(index, encoding="utf-8")
        return old, index

    def unpublished(self, life):
        self.assertTrue(until(lambda: {one["state"] for one in life.showcase.rows()} == {"not published"}))
        self.assertEqual({one["reason"] for one in life.showcase.rows()}, {FROM_BEFORE})
        self.settled(life)
        self.settled(self.bo)
        self.assertEqual((self.shared._shared.after(0), self.names(self.bo, SHOWCASE)), ([], []))
        return [(one["title"], one["by"], one["kind"], one["summary"]) for one in reversed(life.showcase.rows())]

    def test_once_and_nobody_else_gets_them(self):
        old, index = self.old()
        ada = self.service.life("ada")
        works = [("Note", "agent", "markdown", "short"), ("Dot", "agent", "image", "")]
        self.assertEqual(self.unpublished(ada), works)
        self.assertEqual([(one["title"], one["state"]) for one in self.route()["items"]], [("Dot", "not published"), ("Note", "not published")])
        self.assertEqual(self.route(id="1")["item"]["content"], "# old")
        self.assertEqual((old / "index.json.moved").read_text(encoding="utf-8"), index)
        self.assertEqual((old / "items.moved" / "s2-dot.png").read_bytes(), PNG)
        self.assertEqual(json.loads((ada.identity.directory / "showcase-moved.json").read_text(encoding="utf-8")),
                         {"done": True, "works": {"s1": f"{SHOWCASE}/1", "s2": f"{SHOWCASE}/2"}})
        self.service.close_life("ada")
        shutil.copytree(old / "items.moved", old / "items")  # an earlier version was used again
        (old / "index.json").write_text(index, encoding="utf-8")
        ada = self.service.life("ada")
        self.assertEqual(self.unpublished(ada), works)

        self.assertEqual(self.tool(ada, "publish", id="2")["item"]["state"], "published")
        there, = self.arrives(self.bo)
        self.assertEqual((there["title"], there["by"], self.bo.showcase.item(there["id"])["content_b64"]), ("Dot", "harness:ada", "iVBORw0KGgoA/w=="))
        self.assertEqual([one["state"] for one in ada.showcase.rows()], ["published", "not published"])
        self.assertEqual(self.call(ada, SHOWCASE, "publish", work=f"{SHOWCASE}/1"), f"{SHOWCASE}/1")
        self.assertEqual([one["title"] for one in self.arrives(self.bo, 2)], ["Dot", "Note"])

    def test_what_was_cut_short_does_not_go_out(self):
        self.old()
        with mock.patch.object(Life, "_answer_from_outside", lambda *_: None):
            ada = self.service.life("ada")  # the world never hears what became of them
            self.assertTrue(until(lambda: all(one["request"] for one in ada.showcase._known["brought"].values())))
            self.assertEqual({one["state"] for one in ada.showcase.rows()}, {"publishing"})
            self.service.close_life("ada")
        ada = self.service.life("ada")
        self.assertEqual(len(self.unpublished(ada)), 2)

    def test_in_a_world_begun_anew(self):
        self.old()
        for state in ("publishing", "not published"):
            with self.subTest(state), contextlib.redirect_stdout(io.StringIO()):
                with mock.patch.object(Life, "_answer_from_outside", lambda *_: None) if state == "publishing" else contextlib.nullcontext():
                    ada = self.service.life("ada")
                    self.assertTrue(until(lambda: {one["state"] for one in ada.showcase.rows()} == {state}))
                    self.service.close_life("ada")
                (ada.identity.directory / "world" / "world.db").write_bytes(b"this is no database" * 100)
                self.assertEqual([title for title, *_ in self.unpublished(self.service.life("ada"))], ["Note", "Dot"])
                self.service.close_life("ada")


if __name__ == "__main__":
    unittest.main()
