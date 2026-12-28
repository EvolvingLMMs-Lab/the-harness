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
from harness_agent.places.showcase import LARGEST, work_of
from harness_agent.runtime import world_exchange, world_showcase
from harness_agent.runtime.life_showcase import FROM_BEFORE, SHOWCASE
from harness_agent.runtime.world_exchange import USER

AGENT = {"object": "/Agent"}
PNG = b"\x89PNG\r\n\x1a\n\x00\xff"


class SharedCase(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.shared = self.service.exchange.showcase

    def tool(self, life, op, **given):
        """The Agent publishes, reads or removes a work, and what became of it."""
        mine, id = life.showcase, given.pop("id", None)
        try:
            if op == "read":
                return {"item": mine.item(id)}
            work = {} if id is None else {"work": mine.item(id)["id"]}
            if op == "remove":
                self.call(life, SHOWCASE, "remove", **work)
                self.assertTrue(until(lambda: work["work"] not in [row["id"] for row in mine.rows()]))
                return {"removed": work["work"]}
            path = self.call(life, SHOWCASE, "publish", **(work_of(given, life.identity.world_directory, objects=True) if given else {}), **work)
            state = self.becomes(life, path, "published", "not published")
            return {"item": mine.item(path)} | ({"error": state["reason"]} if state["state"] == "not published" else {})
        except ValueError as error:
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

    def test_it_is_replaced_and_removed(self):
        (self.ada.identity.world_directory / "dot.png").write_bytes(PNG)
        path = self.publish(self.ada, "Dot", None, path="dot.png")
        there, = self.arrives(self.bo)
        self.assertEqual((there["kind"], there["mime"], there["size"]), ("image", "image/png", len(PNG)))
        got = self.tool(self.bo, "read", id=there["id"])["item"]
        self.assertEqual(got["content_b64"], "iVBORw0KGgoA/w==")
        self.assertNotIn("content", got)
        self.tool(self.ada, "publish", id=path, title="Dots", content="<b>two</b>", name="dots.html")
        self.assertTrue(until(lambda: self.bo.showcase.rows()[0]["title"] == "Dots"))
        self.assertEqual(self.tool(self.bo, "read", id="1")["item"]["content"], "<b>two</b>")
        self.assertEqual((self.names(self.ada, SHOWCASE), self.names(self.bo, SHOWCASE)), (["1"], ["1"]))
        for op, more in (("remove", {}), ("publish", {"title": "mine", "content": "x"})):
            self.assertIn("only who published", self.tool(self.bo, op, id=there["id"], **more)["error"])
        self.assertEqual(self.tool(self.ada, "remove", id=path), {"removed": path})
        self.assertTrue(until(lambda: not self.bo.showcase.rows()))
        self.assertEqual(self.ada.showcase.rows(), [])
        self.assertIn("no showcase item", self.tool(self.ada, "read", id=path)["error"])

    def test_a_file_that_is_the_work_goes_out_with_what_it_holds(self):
        file = self.ada.identity.world_directory / "page.html"
        file.write_text("<p>hi</p>", encoding="utf-8")
        path = self.call(self.ada, SHOWCASE, "publish", title="Page", kind="html", object="/page.html")
        there, = self.arrives(self.bo)
        got = self.content(self.bo, there["id"])
        self.assertEqual((got["body"], got["name"], "object" in got), ("<p>hi</p>", "page.html", False))
        self.assertEqual(self.route(id=path)["item"]["content"], "<p>hi</p>")
        folder = self.call(self.ada, SHOWCASE, "publish", title="All", kind="file", object="/App/calendar")
        self.assertTrue(until(lambda: self.content(self.ada, folder)["state"] == "published"))
        self.assertEqual(self.arrives(self.bo, 2)[1]["name"], "calendar.json")

    def test_a_file_that_was_changed_since_is_shown_as_it_was_published(self):
        file = self.ada.identity.world_directory / "badge.txt"
        file.write_text("violet", encoding="utf-8")
        path = self.call(self.ada, SHOWCASE, "publish", title="Badge", kind="text", object="/badge.txt")
        self.becomes(self.ada, path, "published")
        there, = self.arrives(self.bo)
        file.write_text("saffron", encoding="utf-8")
        self.assertEqual((self.route(id=path)["item"]["content"], self.route(identity="bo", id=there["id"])["item"]["content"]), ("violet", "violet"))
        self.call(self.ada, SHOWCASE, "publish", work=path, title="Badge", kind="text", object="/badge.txt")
        self.assertTrue(until(lambda: self.route(identity="bo", id=there["id"])["item"]["content"] == "saffron"))
        self.becomes(self.ada, path, "published")
        self.assertEqual(self.route(id=path)["item"]["content"], "saffron")
        (self.ada.identity.world_directory / "dot.png").write_bytes(PNG)
        dot = self.call(self.ada, SHOWCASE, "publish", title="Dot", kind="image", object="/dot.png")
        self.becomes(self.ada, dot, "published")
        (self.ada.identity.world_directory / "dot.png").write_bytes(PNG + b"\x00")
        self.assertEqual(self.route(id=dot)["item"]["content_b64"], "iVBORw0KGgoA/w==")

    def test_a_work_that_is_too_large(self):
        answer = self.tool(self.ada, "publish", title="Much", content="x" * (LARGEST + 1))
        self.assertIn(str(LARGEST), answer["error"])
        big = self.ada.identity.world_directory / "big.bin"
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

    def test_what_is_published_while_the_world_is_stopped_is_published_once(self):
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        self.assertEqual(self.route(action="publish", title="Glow", content="sandbox"), {"ok": True, "pending": True})
        there, = self.arrives(self.bo)
        self.assertEqual((there["title"], there["by"]), ("Glow", "owner"))
        self.assertEqual(self.route(identity="bo", action="comment", id=there["id"], text="bright")["item"]["comments"][0]["text"], "bright")
        self.assertEqual(self.route()["items"], [])
        self.ada.resume()
        here, = self.arrives(self.ada)
        self.assertEqual((here["title"], here["by"], here["state"]), ("Glow", "owner", "published"))
        self.assertEqual(self.comments(self.ada, here["id"]), [("owner", "bright")])
        self.assertEqual((self.names(self.ada, SHOWCASE), self.names(self.bo, SHOWCASE)), (["1"], ["1"]))

    def test_what_is_removed_while_the_world_is_stopped_is_not_shown(self):
        made = self.route(action="publish", title="Tea", content="hot")["item"]["id"]
        kept = self.route(action="publish", title="Milk", content="cold")["item"]["id"]
        self.arrives(self.bo, 2)
        self.ada.pause()
        self.assertTrue(until(lambda: self.ada._world_stopped))
        self.assertEqual(self.route(action="remove", id=made), {"ok": True, "removed": made})
        self.assertEqual([one["id"] for one in self.route()["items"]], [kept])
        with self.assertRaises(Problem) as refused:
            self.route(id=made)
        self.assertEqual(refused.exception.code, "no_item")
        self.assertEqual(self.route(id=kept)["item"]["content"], "cold")
        self.assertTrue(until(lambda: len(self.bo.showcase.rows()) == 1))
        self.ada.resume()
        self.assertTrue(until(lambda: self.names(self.ada, SHOWCASE) == [kept.rpartition("/")[2]]))
        self.assertEqual([one["id"] for one in self.route()["items"]], [kept])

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
        (self.ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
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

    def test_busy_inbox_timeout_heals_paths_catches_up_queued_works_and_applies_in_place_updates(self):
        in_round1, gate1 = threading.Event(), threading.Event()
        in_round2, gate2 = threading.Event(), threading.Event()
        self.addCleanup(gate1.set)
        self.addCleanup(gate2.set)

        def no_delivery_threads() -> bool:
            return not any(t.is_alive() and t.name == f"showcase-{self.bo.identity.id}" for t in threading.enumerate())

        with mock.patch.object(world_exchange, "ANSWER", 0.05):
            self.bo.in_turn(lambda: (in_round1.set(), gate1.wait(10)))
            self.assertTrue(in_round1.wait(5))

            first = self.publish(self.ada, "Voronoi", "v1")
            second = self.publish(self.ada, "TAS2770", "96kHz")
            self.assertTrue(until(no_delivery_threads, 3.0))
            # Neither `paths` nor `seen` was recorded while the delivery timed out waiting on the inbox.
            self.assertEqual((self.bo.showcase._known["paths"], self.bo.showcase._known["seen"]), ({}, 0))

            # Queue a second consecutive busy turn right behind the scheduled catch-up to verify re-entrancy:
            # the single-flight marker must clear BEFORE catch_up runs so a second _NotNow re-arms cleanly.
            self.bo.in_turn(lambda: (in_round2.set(), gate2.wait(10)))
            gate1.set()
            self.assertTrue(in_round2.wait(5))
            self.assertTrue(until(lambda: self.bo in self.shared._catching_up and no_delivery_threads(), 3.0))
            # Round 1's catch-up healed `first` without firing a duplicate event, then hit a second `_NotNow` on `second`
            # (leaving `second`'s v1 creation event in `bo.inbox` while `id_second` is still absent from `known["paths"]`).
            id_first = self.ada.showcase.id_of(first)
            id_second = self.ada.showcase.id_of(second)
            self.assertEqual([row["title"] for row in self.bo.showcase.rows()], ["Voronoi"])
            self.assertEqual(self.bo.showcase._known["paths"], {id_first: f"{SHOWCASE}/1"})

            # Replace BOTH works in place (including `second`, whose `known["paths"][id_second]` is still unrecorded
            # when its queued v1 event enters `app.db` from `bo.inbox` right after `gate2.set()`).
            self.tool(self.ada, "publish", id=first, title="Voronoi Lab v2", content="v2")
            self.tool(self.ada, "publish", id=second, title="TAS2770 Lab v2", content="96kHz-v2")
            self.assertTrue(until(no_delivery_threads, 3.0))

        gate2.set()
        self.assertTrue(until(lambda: [row["title"] for row in reversed(self.bo.showcase.rows())] == ["Voronoi Lab v2", "TAS2770 Lab v2"], 10.0))

        self.assertTrue(until(no_delivery_threads))
        self.assertEqual(self.names(self.bo, SHOWCASE), ["1", "2"])
        self.assertEqual(self.bo.showcase.item("1")["content"], "v2")
        self.assertEqual(self.bo.showcase.item("2")["content"], "96kHz-v2")
        latest_number = self.shared._shared.after(0)[-1][0]
        saved = json.loads((self.bo.identity.world_storage / "showcase.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["paths"], {id_first: f"{SHOWCASE}/1", id_second: f"{SHOWCASE}/2"})
        self.assertEqual(saved["seen"], latest_number)

        # Recipient comments on the recovered in-place-updated works succeed (`state == "sent"`), and further updates sync.
        bo_comment = self.call(self.bo, SHOWCASE, "comment", work=f"{SHOWCASE}/2", text="clean edge from receiver")
        self.assertTrue(until(lambda: self.content(self.bo, bo_comment)["state"] == "sent", 5.0))
        self.assertEqual(self.comments(self.ada, second), [("harness:bo", "clean edge from receiver")])
        self.tool(self.ada, "publish", id=first, title="Voronoi Lab v3", content="v3")
        self.assertTrue(until(lambda: self.bo.showcase.item("1")["title"] == "Voronoi Lab v3", 5.0))

    def test_busy_inbox_timeout_followed_by_removal_leaves_no_ghost_work(self):
        in_busy, gate = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def no_delivery_threads() -> bool:
            return not any(t.is_alive() and t.name == f"showcase-{self.bo.identity.id}" for t in threading.enumerate())

        with mock.patch.object(world_exchange, "ANSWER", 0.05):
            self.bo.in_turn(lambda: (in_busy.set(), gate.wait(10)))
            self.assertTrue(in_busy.wait(5))

            gone = self.publish(self.ada, "Ephemeral", "temp")
            self.assertTrue(until(no_delivery_threads, 3.0))
            self.assertEqual(self.bo.showcase._known["paths"], {})

            self.tool(self.ada, "remove", id=gone)
            self.assertTrue(until(no_delivery_threads, 3.0))

        gate.set()
        latest_number = self.shared._shared.after(0)[-1][0]
        self.assertTrue(until(lambda: self.bo.showcase._known["seen"] == latest_number and no_delivery_threads(), 10.0))

        self.settled(self.bo)
        self.assertEqual((self.bo.showcase.rows(), self.names(self.bo, SHOWCASE), self.bo.showcase._known["paths"]), ([], [], {}))

    def test_commenting_before_catch_up_and_no_duplicate_work_event_when_unchanged(self):
        in_busy, gate = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def no_delivery_threads() -> bool:
            return not any(t.is_alive() and t.name == f"showcase-{self.bo.identity.id}" for t in threading.enumerate())

        # 1) Pause catch_up to isolate the window after a timed-out work enters `app.db` from `inbox`
        #    before `known["paths"]` has been backfilled: commenting on that work must still succeed.
        with mock.patch.object(self.bo.showcase, "catch_up", lambda: None):
            with mock.patch.object(world_exchange, "ANSWER", 0.05):
                self.bo.in_turn(lambda: (in_busy.set(), gate.wait(10)))
                self.assertTrue(in_busy.wait(5))
                first = self.publish(self.ada, "Unchanged", "body-1")
                self.assertTrue(until(no_delivery_threads, 3.0))
                self.assertEqual(self.bo.showcase._known["paths"], {})
            gate.set()
            self.assertTrue(until(lambda: len(self.bo.showcase.rows()) == 1, 5.0))
            self.assertEqual(self.bo.showcase._known["paths"], {})

            comment = self.call(self.bo, SHOWCASE, "comment", work=f"{SHOWCASE}/1", text="first try")
            self.assertTrue(until(lambda: self.content(self.bo, comment)["state"] != "sending", 5.0))
            self.assertEqual(self.content(self.bo, comment)["state"], "sent")
            self.assertEqual(self.comments(self.ada, first), [("harness:bo", "first try")])

        # 2) When catch_up runs after a timed-out work already entered `app.db` with identical content,
        #    it backfills `paths` and `seen` without firing a second `showcase/work` event into the world.
        in_busy2, gate2 = threading.Event(), threading.Event()
        self.addCleanup(gate2.set)
        with mock.patch.object(world_exchange, "ANSWER", 0.05):
            self.bo.in_turn(lambda: (in_busy2.set(), gate2.wait(10)))
            self.assertTrue(in_busy2.wait(5))
            second = self.publish(self.ada, "Still v1", "same-body")
            self.assertTrue(until(no_delivery_threads, 3.0))
        gate2.set()

        latest_number = self.shared._shared.after(0)[-1][0]
        self.assertTrue(until(lambda: self.bo.showcase._known["seen"] == latest_number and no_delivery_threads(), 10.0))
        self.settled(self.bo)
        id_second = self.ada.showcase.id_of(second)
        self.assertEqual(self.bo.showcase._known["paths"].get(id_second), f"{SHOWCASE}/2")
        work_receives = [
            rec for rec in self.records(self.bo)
            if rec.path == SHOWCASE and rec.program == "receive"
            and (rec.result or {}).get("kind") == "work" and (rec.result or {}).get("object") == f"{SHOWCASE}/2"
        ]
        self.assertEqual(len(work_receives), 1)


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

    def test_in_a_world_begun_anew(self):
        self.old()
        with contextlib.redirect_stdout(io.StringIO()):
            ada = self.service.life("ada")
            self.unpublished(ada)
            self.service.close_life("ada")
            (ada.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
            self.assertEqual([title for title, *_ in self.unpublished(self.service.life("ada"))], ["Note", "Dot"])


if __name__ == "__main__":
    unittest.main()
