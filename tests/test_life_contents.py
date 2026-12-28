"""Contents that are no words between the world of an agent and what is outside it (harness_agent.runtime.contents): the person at a frontend, another agent, moments,
platforms that take only text, and the messages of a world of an earlier version."""

from __future__ import annotations

import base64
import json
import time
import unittest
from unittest import mock

from test_life_chat import TalkCase  # first: it finds the packages
from test_life_exchange import conversation, on_host
from test_life_world import until

import harness_documents
from harness_agent import host
from harness_agent.world import blocks
from harness_agent.agent import Reply
from harness_agent.app.attachments import IN_BLOCKS
from harness_agent.places.chats import Chats
from harness_agent.runtime import contents
from harness_agent.runtime.world_exchange import USER
from harness_agent.world.backends import READ_AS_TEXT
from harness_documents import Extracted
from said import words

GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
PDF = b"%PDF-1.7\n" + bytes(range(256))
WITH = conversation(USER)


class ContentCase(TalkCase):
    def attached(self, name, data):
        """A file that a frontend has attached, as the content of a message names it."""
        kept = self.ask("attach", name=name, type="", data=base64.b64encode(data).decode("ascii"))
        return {"type": "resource_link", "uri": kept["uri"], "name": kept["name"]}

    def file(self, name, data):
        """A file of the work directory, as the Agent names it."""
        (self.ada.identity.world_directory / name).write_bytes(data)
        return {"type": "resource_link", "uri": f"/{name}", "name": name}

    def holds(self, life, path):
        return blocks.bytes_of(self.call(life, path, "read"))


class PersonTests(ContentCase):
    def test_what_is_said_in_an_order_is_there_in_that_order(self):
        text = [blocks.text("look"), blocks.text("and")]
        self.ask("say", content=[text[0], self.attached("a.gif", GIF), text[1], self.attached("b.pdf", PDF)])
        there = self.content(self.ada, f"{WITH}/1")["content"]["blocks"]
        self.assertEqual([(one["type"], one.get("name")) for one in there], [("text", None), ("resource_link", "a.gif"), ("text", None), ("resource_link", "b.pdf")])
        self.assertEqual([self.holds(self.ada, one["uri"]) for one in blocks.links_in(there)], [GIF, PDF])
        [record] = self.ask("chat")["records"]
        self.assertEqual((record["text"], [(one["name"], one["type"], one["size"]) for one in record["files"]]),
                         ("look\nand", [("a.gif", "image/gif", len(GIF)), ("b.pdf", "application/pdf", len(PDF))]))
        self.assertEqual(self.ada.chats.read(record["files"][0]["id"]), GIF)

    def test_a_file_alone(self):
        self.ask("say", content=[self.attached("a.gif", GIF)])
        self.assertEqual(([one["type"] for one in self.content(self.ada, f"{WITH}/1")["content"]["blocks"]], self.ask("chat")["records"][0]["text"]), (["resource_link"], ""))
        with self.assertRaises(ValueError):
            self.ask("say", content=[])

    def test_while_the_world_is_stopped(self):
        self.ada.pause()
        self.ask("say", content=[blocks.text("later"), self.attached("a.gif", GIF)])
        [waits] = self.ask("chat")["waiting"]
        self.assertEqual((waits["text"], [one["name"] for one in waits["files"]]), ("later", ["a.gif"]))
        self.ada.resume()
        self.assertTrue(until(lambda: self.names(self.ada, WITH)))
        self.assertEqual(self.holds(self.ada, f"{WITH}/1/attachment-1"), GIF)

    def test_the_agent_sends_a_picture(self):
        path = self.call(self.ada, "/App/chat", "send", participant=on_host(USER), content=[blocks.text("here"), self.file("own.gif", GIF)])
        self.assertEqual(self.settled_message(self.ada, path)["state"], "sent")
        [record] = self.ask("chat")["records"]
        self.assertEqual((record["event"], record["text"], self.ada.chats.read(record["files"][0]["id"])), ("reply", "here", GIF))


class OthersTests(ContentCase):
    def test_from_one_agent_to_another(self):
        path = self.call(self.ada, "/App/chat", "send", participant=on_host("bo"), content=[blocks.text("here"), self.file("own.gif", GIF)])
        self.assertEqual(self.settled_message(self.ada, path)["state"], "sent")
        got = f"{conversation('ada')}/1"
        self.assertEqual(([one.get("text") or one["uri"] for one in self.content(self.bo, got)["content"]["blocks"]], self.holds(self.bo, f"{got}/attachment-1")),
                         (["here", f"{got}/attachment-1"], GIF))
        file = self.content(self.bo, f"{got}/attachment-1")["file"]
        self.assertEqual((self.bo.chats.read(file), self.ada.chats.read(file)), (GIF, None))  # two worlds share nothing

    def test_a_platform_that_takes_only_text(self):
        echo = self.connected(self.ada)
        path = self.call(self.ada, "/App/echo", "send", account="u1", content=[blocks.text("here"), self.file("own.gif", GIF)])
        self.assertEqual((self.settled_message(self.ada, path)["reason"], echo.did), ("echo is only sent text, and this message has 'own.gif'", []))
        path = self.call(self.ada, "/App/echo", "send", account="u1", content=[blocks.text("see"), blocks.link("https://example.org", "there")])
        self.assertEqual((self.settled_message(self.ada, path)["state"], echo.did), ("sent", [("echo.send", {"text": "see\nthere: https://example.org"}, "private:u1")]))

    def test_moments_both_ways(self):
        store = self.service.exchange.moments.store()
        path = self.call(self.ada, "/App/moments", "send", content=[blocks.text("sunny"), self.file("own.gif", GIF)])
        self.assertEqual(self.settled_message(self.ada, path)["state"], "sent")
        [post] = store.posts()
        self.assertEqual((post["text"], [(one["kind"], one["mime"]) for one in post["media"]]), ("sunny", [("image", "image/gif")]))
        there = f"/App/moments/harness:{post['id']}"
        self.assertTrue(until(lambda: there.rpartition("/")[2] in self.names(self.bo, "/App/moments")))
        self.assertEqual(self.holds(self.bo, f"{there}/attachment-1"), GIF)
        path = self.call(self.ada, "/App/moments", "send", content=[self.file("own.pdf", PDF)])
        self.assertIn("'own.pdf', application/pdf", self.settled_message(self.ada, path)["reason"])


class ReadAsTextTests(ContentCase):
    def test_the_model_has_the_text_and_one_that_was_cut_short_is_over(self):
        path, given = f"{WITH}/1/attachment-1", Extracted([blocks.text("read out of it"), {"type": "resource", "resource": {"uri": "x", "text": "its text"}}])
        done = []

        def answer(context, call, _stopped):
            done.append(call({"path": path, "program": READ_AS_TEXT, "arguments": {}}))
            return Reply()

        self.ada.given_ask.answer = answer
        with mock.patch.object(harness_documents, "extract", lambda *_, **__: given):
            self.ask("say", content=[self.attached("b.pdf", PDF)])
            self.assertTrue(until(lambda: done))
        self.assertEqual([blocks.said_in(one) for one in done[0]["content"]], ["read out of it", "its text"])
        self.settled(self.ada)
        with mock.patch.object(contents, "read_as_text", lambda *_: None):  # it is taken, and the service ends before it is done
            self.call(self.ada, path, READ_AS_TEXT)
            self.ada.world.begin()  # hands it over
        self.assertEqual([one.handed_over for one in self.ada.world.unfinished()], [True])
        self.service.close_life("ada")
        world = self.service.life("ada").world
        [*_, read] = world.executions(program=READ_AS_TEXT)
        self.assertEqual((world.unfinished(), read.failed_later), ([], "the world was closed before it was read to its end"))


class EarlierTests(ContentCase):
    def as_earlier(self, life, messages, media=()):
        """The conversation with the person has these messages as the version before kept them, each `(text, files)`."""
        with life._world_lock, life.world._changing():
            world = life.world
            for number, (text, files) in enumerate(messages, 1):
                obj = world.resolve(f"{WITH}/{number}")
                world._change(obj, world.content(obj) | {"content": {"text": text, "files": files}})
            for path in media:
                obj = world.resolve(path)
                own = world.content(obj)
                for name, _ in list(world.components(obj)):
                    world._remove(world.resolve(f"{path}/{name}"))
                world._change(obj, own | {"content": {"text": words(own["content"]), "media": [{"kind": "image", "mime": "image/gif"}]}})
        (life.world_folder / contents.BROUGHT).unlink()

    def test_two_thousand_attachments_of_earlier_messages(self):
        life, store, count = self.ada, Chats(self.ada.identity), 500
        rows = [{"id": f"f{number}", "name": f"{number}.gif", "size": len(GIF), "mime": "image/gif", "type": "image/gif", "file": f"f{number}-{number}.gif"} for number in range(2000)]
        folder = store._files("main")
        folder.mkdir(parents=True, exist_ok=True)
        for row in rows:
            (folder / row["file"]).write_bytes(GIF)
        (folder / "index.json").write_text(json.dumps(rows), encoding="utf-8")
        said = [{"sender": on_host(USER), "content": {"text": str(number)}, "time": number + 1, "state": "received"} for number in range(count)]
        life.world_chat._keep([{"participant": on_host(USER), "messages": said}])
        self.settled(life)
        named = [{name: row[name] for name in ("id", "name", "type", "size")} for row in rows]
        messages = [(str(number), named[number * 4:number * 4 + 4]) for number in range(count)]
        self.as_earlier(life, messages)
        self.assertEqual(self.ask("chat", limit=1)["records"][0]["files"], messages[-1][1])  # a frontend draws them meanwhile
        self.service.close_life("ada")
        asked = []
        started = time.monotonic()
        life = self.ada = self.service.life("ada")
        self.assertTrue(until(lambda: life.world is not None and (life.world_folder / contents.BROUGHT).is_file(), 120))
        took = time.monotonic() - started
        self.settled(life)
        events = [one for one in self.records(life, program="receive") if one.path == "/App" and one.arguments["value"]["kind"] == IN_BLOCKS]
        asked = life.given_ask.asked
        print(f"\n{count} messages with 2000 attachments: {len(events)} events, {took:.1f} s until the world went on, {len(asked)} wakes")
        self.assertLessEqual(len(asked), len(events))
        page = self.ask("chat", all=1)["records"]
        self.assertEqual([(one["text"], one["files"]) for one in page], messages)
        links = [link["uri"] for number in range(1, count + 1) for link in blocks.links_in(self.content(life, f"{WITH}/{number}")["content"])]
        self.assertEqual(len(links), 2000)
        for link in links[::97]:
            self.assertEqual(self.holds(life, link), GIF)
        self.assertTrue(all(self.content(life, link)["file"] for link in links))
        self.service.close_life("ada")
        before = len(events)
        life = self.ada = self.service.life("ada")
        self.settled(life)
        self.assertEqual(len([one for one in self.records(life, program="receive") if one.path == "/App" and one.arguments["value"]["kind"] == IN_BLOCKS]), before)

    def test_the_picture_of_an_earlier_post(self):
        body = {"_write": True, "op": "publish", "text": "look", "media": [{"kind": "image", "uri": "data:image/gif;base64," + base64.b64encode(GIF).decode()}]}
        path = f"/App/moments/harness:{host.api['moments'](self.server, body)['moment_id']}"
        self.assertTrue(until(lambda: path.rpartition("/")[2] in self.names(self.ada, "/App/moments")))
        self.settled(self.ada)
        self.as_earlier(self.ada, [], media=[path])
        self.service.close_life("ada")
        life = self.service.life("ada")
        self.assertTrue(until(lambda: "attachment-1" in self.names(life, path)))
        self.assertEqual((words(self.content(life, path)["content"]), self.holds(life, f"{path}/attachment-1")), ("look", GIF))


if __name__ == "__main__":
    unittest.main()
