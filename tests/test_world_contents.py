"""Contents that are no words, from where they come in until the model has them (harness_agent.world.blocks, app.attachments, agent.context, agent.fitting): in a message, a
post, a comment, a file of the work directory and a work. A stand-in takes the place of the model, and says what it takes; mostly one also takes the place of what reads
documents."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/documents", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import harness_documents
import test_world_agent_tick
from harness_agent.world import blocks
from harness_agent.agent import Reply, context, situation
from harness_agent.agent.fitting import Takes
from harness_agent.app import exchanged, natives
from harness_agent.app.attachments import IN_BLOCKS, stored
from harness_agent.runtime import contents
from harness_agent.runtime.world_ask import told
from harness_agent.world import EXTERNAL_EVENT, WorkDirectory, WorldError
from harness_agent.world.backends import READ_AS_TEXT
from harness_documents import Extracted, Missing
from said import said, words
from test_world_agent_context import ContextCase, programs_in
from test_world_agent_wake import ADA, BOB, call, calls_in, cause_in, one_after_another, part

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
PDF = b"%PDF-1.7\n" + bytes(range(256))
KINDS = {"note.txt": ("text/plain", "tea at four é".encode()), "cat.png": ("image/png", PNG), "song.mp3": ("audio/mpeg", b"ID3" + PNG[8:]),
         "clip.mp4": ("video/mp4", b"\0\0\0\x18ftypmp42" + PNG[8:]), "plan.pdf": ("application/pdf", PDF), "all.zip": ("application/zip", b"PK\x03\x04" + PNG[8:])}


class Store:
    """The store of the App, in memory."""

    def __init__(self):
        self.files = {}

    def read(self, id):
        return self.files.get(id)

    def keep(self, name, mime_type, data):
        id = f"f{len(self.files) + 1}"
        self.files[id] = data
        return {"id": id, "name": name}


class Reads:
    """In place of what reads documents. `gives` is the text it finds, or the reason why there is none."""

    def __init__(self):
        self.asked, self.gives, self.reason, self.before = [], "the text of it", None, lambda: None

    def __call__(self, source, mime_type, *, name, uri, most_text, room=0, stopped=lambda: False):
        self.asked.append((name, room))
        self.before()
        if self.reason is not None:
            return Extracted(missing=[Missing("the whole file", self.reason)])
        return Extracted([blocks.text(f"read out of {name} by a program"), {"type": "resource", "resource": {"uri": uri, "mimeType": "text/markdown", "text": self.gives}}])


class ContentCase(ContextCase):
    def setUp(self):
        self.store_of_files, self.reads, self.folder = Store(), Reads(), None
        for patched in (mock.patch.object(test_world_agent_tick, "natives", lambda components: natives(components, self.store_of_files)),
                        mock.patch.object(harness_documents, "extract", self.reads)):
            patched.start()
            self.addCleanup(patched.stop)
        super().setUp()
        self.stand_in.answer = self.ANSWER

    # What the model does if a test says nothing else: it changes something, or the next message of the kind would not wake it.
    DOES = call("/App/probe", "ok", n=0)
    ANSWER = staticmethod(one_after_another(DOES))

    def woken(self, *calls, **more):
        wake = super().woken(*calls, self.DOES, **more)
        self.stand_in.answer = self.ANSWER
        return wake

    def says(self, text, participant=ADA, *calls):
        found = super().says(text, participant, *calls, self.DOES)
        self.stand_in.answer = self.ANSWER
        return found

    def world(self, *names, **options):
        if self.folder is None:
            self.folder = self.base / "work"
            self.folder.mkdir()
        options["top_level"] = options.get("top_level", {}) | {"workspace": WorkDirectory(self.folder)}
        return super().world(*names, **options)

    def take(self, execution):
        if execution.record.program == READ_AS_TEXT:
            threading.Thread(target=contents.read_as_text, args=(execution, lambda: False), daemon=True).start()
        else:
            super().take(execution)

    def takes(self, *types, room=None, file=None, results=None, before=lambda: None, embeds=True):
        """From now on the model takes contents of these types, or if none is given all. `received` has what it was given each time, `held` what the context had then."""
        self.received, self.held, self.returned = [], [], []

        def block(one):
            if one["type"] == "resource" and "text" in one["resource"]:
                return embeds
            return one["type"] in ("text", "resource_link") or not types or blocks.mime_type_of(one) in types

        def ask(entries, *, on_begin, call):
            execution = self.model.begin(None)
            on_begin(execution)
            call.asked()
            if not self.received:
                before()
            given = entries.for_model(Takes(block, room, file), results)
            self.received.append(told(given))
            self.held.append(told(self.contexts()[max(self.contexts(), key=int)]))  # of the wake, that is later than its tick
            try:
                return self.stand_in.answer(given, None)
            finally:
                self.model.report(execution, {"cost_usd": 0.01}, finished=True)

        self.go._ask = ask

    def file(self, name, data=None):
        """A block that names a file of the store."""
        data = KINDS[name][1] if data is None else data
        return stored(self.store_of_files.keep(name, "", data)["id"], name, blocks.type_of(data, name), len(data))

    def sends(self, *content, participant=ADA, answer=(), **more):
        """A message of a participant has come and its wake is over. Gives its path."""
        self.stand_in.answer = one_after_another(*answer, self.DOES)
        event = exchanged("chat", "message", participant=participant, content={"blocks": list(content)} | more)
        tick = self.tick_of(self.w.event_occurred(EXTERNAL_EVENT, event))
        self.settled()
        self.stand_in.answer = self.ANSWER
        return tick.arguments["events"][0]["value"]["object"]

    def for_attachment(self, number=1):
        """What the model was given first from the content of an attachment on."""
        given = self.received[0]
        return given[next(place for place, one in enumerate(given) if one["type"] == "text" and one["text"].endswith(f"/attachment-{number} gives:")) + 1:]

    def loses(self, path):
        """The object at a path is removed."""
        with self.w._changing():
            self.w._remove(self.w.resolve(path))

    def of_type(self, mime_type, given=None):
        return [one for one in (self.received[-1] if given is None else given) if one["type"] not in ("text", "resource_link") and blocks.mime_type_of(one) == mime_type]

    def as_agent(self, path, program, **arguments):
        """What a call of the Agent gives, in a wake; an exception if it failed."""
        self.takes()
        wake = self.woken(call(path, program, **arguments))
        if "failed" in wake.calls[0]:
            raise WorldError(wake.calls[0]["failed"])
        return wake.calls[0]


class MessageTests(ContentCase):
    def test_the_blocks_keep_their_order_and_each_file_is_an_object(self):
        text = [{"type": "text", "text": one} for one in ("look", "and this")]
        path = self.sends(text[0], self.file("cat.png"), text[1], self.file("plan.pdf"))
        self.assertEqual(self.content(path)["content"]["blocks"], [
            text[0], {"type": "resource_link", "uri": f"{path}/attachment-1", "name": "cat.png", "mimeType": "image/png", "size": len(PNG)},
            text[1], {"type": "resource_link", "uri": f"{path}/attachment-2", "name": "plan.pdf", "mimeType": "application/pdf", "size": len(PDF)}])
        self.assertEqual(self.names(path), ["attachment-1", "attachment-2"])
        changes = {change.path: one for one in self.w.executions() for change in one.changed if change.how == "created"}
        event = {name: next(one.number for one in self.chain(changes[name]) if one.path == "/App") for name in (path, f"{path}/attachment-1")}
        self.assertEqual(len(set(event.values())), 1)  # by the same change
        only = self.sends(self.file("cat.png"))
        self.assertEqual([one["type"] for one in self.content(only)["content"]["blocks"]], ["resource_link"])

    def chain(self, record):
        while record is not None:
            yield record
            record = next(self.w.executions(record.cause.number - 1, limit=1)) if hasattr(record.cause, "number") else None

    def test_reading_an_attachment(self):
        for name, (mime_type, data) in KINDS.items():
            with self.subTest(name):
                path = f"{self.sends(self.file(name))}/attachment-1"
                block = self.do(path, "read")
                self.assertTrue(blocks.is_block(block))
                self.assertEqual((blocks.mime_type_of(block), blocks.bytes_of(block), blocks.uri_of(block)), (mime_type, data, path))
                self.assertEqual(block["type"], {"image/png": "image", "audio/mpeg": "audio"}.get(mime_type, "resource"))
        odd = "茶".encode("gb18030")  # text in another encoding: nothing here guesses which
        block = self.do(f"{self.sends(self.file('tea.txt', odd))}/attachment-1", "read")
        self.assertEqual((block["resource"]["mimeType"], base64.b64decode(block["resource"]["blob"])), ("text/plain", odd))

    def test_a_file_that_is_gone(self):
        path = self.sends(self.file("cat.png"))
        self.store_of_files.files.clear()
        self.assertEqual(self.do(f"{path}/attachment-1", "read"), {"type": "text", "text": "The file cat.png cannot be got: it is not where the App kept it."})

    def test_it_is_an_object_like_others(self):
        path = self.sends(self.file("cat.png"))
        self.go_to(path)
        there = self.do("/Agent", "adjacent_objects")["objects"]
        self.assertEqual([one["name"] for one in there], ["attachment-1"])
        self.assertIn("read", there[0]["programs"])
        self.assertGreater(self.w.strength(self.w.resolve(f"{path}/attachment-1")), 0)
        with self.w._changing():
            obj = self.w.resolve(f"{path}/attachment-1")
            self.w._change(obj, self.w.content(obj) | {"permissions": {"read": {"*": False}}})
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.as_agent(f"{path}/attachment-1", "read")

    def test_the_event_names_the_attachments_and_has_no_content(self):
        self.takes()
        path = self.sends({"type": "text", "text": "a word of it"}, self.file("cat.png"))
        [event] = [one.result for one in self.w.executions(program="receive") if one.path == "/App"]
        self.assertEqual({name: event[name] for name in ("kind", "object", "attachments")}, {"kind": "message", "object": path, "attachments": [f"{path}/attachment-1"]})
        self.assertNotIn("a word", json.dumps(event))
        shown = json.dumps([one for one in self.received[-1] if one["type"] == "text" and not one["text"].startswith("What the program `read` of /App/chat/test:ada gives")])
        self.assertEqual(shown.count("a word of it"), 1)
        # What the message says holds for what divides the ticks: the attachment is in it, and it has the path of it.
        uris = [one["uri"] for one in blocks.links_in(self.do(path, "read"))]
        self.assertEqual((uris, [self.w.path(self.w.container(self.w.resolve(one))) for one in uris]), ([f"{path}/attachment-1"], [path]))
        self.sends({"type": "text", "text": "only words"})
        self.assertNotIn("attachments", [one.result for one in self.w.executions(program="receive") if one.path == "/App"][-1])

    def test_one_wake_and_no_node_for_each(self):
        """A message has one wake, and the node that grows from it is for the message. None is for an attachment, or for what the Agent sends."""
        self.takes()
        self.sends(self.file("cat.png"), self.file("song.mp3"), self.file("plan.pdf"))
        self.assertEqual(len(self.ended), 1)
        for _ in range(10):
            (self.folder / "own.png").write_bytes(PNG)
            self.as_agent("/App/chat", "send", participant=ADA, content=[{"type": "resource_link", "uri": "/own.png", "name": "own.png"}])
        came = [one["object"] for wake in self.ended for one in situation.came(wake.tick.situation)]
        self.assertEqual((len(came), len(set(came)), [len(wake.grown) for wake in self.ended]), (11, 11, [1] * 11))
        items = [judgment["item"] for node in self.do("/Agent/behavior_tree", "read") if node["kind"] == "leaf" for judgment in node["condition"]]
        self.assertEqual({one["object"] for one in items if one != "cause" and one.get("object")}, set(came))
        self.assertFalse([path for path in came if "attachment" in path])

    def test_the_first_messages_of_two_participants(self):
        self.takes()
        self.sends(self.file("cat.png"))
        self.sends(said("hi")["blocks"][0], participant=BOB)
        self.assertEqual(len(self.ended), 2)
        self.assertEqual(len({one.node for one in self.ended} | {one.grown[0] for one in self.ended if one.grown}), 3)  # each has a node of its own

    def test_edited_words_leave_the_attachments(self):
        path = self.sends({"type": "text", "text": "look"}, self.file("cat.png"))
        self.enters("chat", "changed", participant=ADA, object=path, content={"change": "edited", "text": "see"})
        self.assertEqual([one.get("text") or one["uri"] for one in self.content(path)["content"]["blocks"]], ["see", f"{path}/attachment-1"])


class NearTests(ContentCase):
    """The Agent is where the signals of what the App creates are received."""

    AT = FAR = "/"

    def came(self, after):
        """What each tick since was for."""
        return [[one["object"] for one in measured.arguments["came"]] for measured in self.w.executions(after, program="measure")]

    def test_attachments_come_with_their_message(self):
        after, ended = self.last(), len(self.ended)
        path = self.sends(self.file("cat.png"), self.file("song.mp3"), self.file("plan.pdf"))
        self.assertEqual(self.names(path), ["attachment-1", "attachment-2", "attachment-3"])
        self.assertEqual((self.came(after), len(self.ended) - ended), ([[path]], 1))

    def test_a_content_comes_after_the_text_that_it_is_of(self):
        self.takes()
        self.sends(self.file("cat.png"))
        [cause] = [place for place, one in enumerate(self.received[0]) if one.get("text", "").startswith("What caused this wake")]
        [image] = [place for place, one in enumerate(self.received[0]) if one["type"] == "image"]
        self.assertGreater(image, cause)

    def test_earlier_messages_that_become_as_they_are_now_wake_it_once(self):
        path = self.sends({"type": "text", "text": "one"})
        files = [{"id": self.store_of_files.keep(name, "", data)["id"], "name": name, "type": mime_type, "size": len(data)} for name, (mime_type, data) in KINDS.items()]
        with self.w._changing():
            obj = self.w.resolve(path)
            self.w._change(obj, self.w.content(obj) | {"content": {"text": "one", "files": files}})
        ended = len(self.ended)
        self.enters("chat", IN_BLOCKS, content={"objects": [{"object": path}]})
        self.assertEqual((len(self.names(path)), len(self.ended) - ended), (len(KINDS), 1))


class EverywhereTests(ContentCase):
    """Each kind of content in each place, from where it comes in to what the model is given."""

    def each(self, comes, **options):
        for name, (mime_type, data) in KINDS.items():
            with self.subTest(name):
                self.takes(**options)
                comes(name, data)
                found = [blocks.bytes_of(one) for one in self.of_type(mime_type)]
                self.assertEqual(found, [data])
                self.assertEqual(self.received, self.held)

    def test_in_the_chat(self):
        self.each(lambda name, _data: self.sends(self.file(name)))

    def test_in_a_group(self):
        group = {"platform": "test", "group": "g"}
        self.each(lambda name, _data: self.enters("group_chat", "message", participant=ADA, content={"group": group, "message": {"blocks": [self.file(name)]}}))

    def test_in_moments(self):
        def post(name, _data):
            self.enters("moments", "post", participant=ADA, content={"id": name, "post": {"blocks": [self.file(name)]}})
        self.each(post)

        def comment(name, _data):
            self.enters("moments", "comment", participant=BOB, content={"blocks": [self.file(name)]}, object="/App/moments/test:cat.png")
        self.each(comment)

    def test_in_the_work_directory(self):
        def called(name, data):
            (self.folder / name).write_bytes(data)
            self.woken(call(f"/{name}", "read"))
        self.each(called)

    def test_in_the_showcase(self):
        def work(name, data):
            self.enters("showcase", "work", participant=ADA, content={"title": name, "kind": "file", "body": data, "name": name})
        self.each(work)


class ContextTests(ContentCase):
    def test_what_a_message_contains_is_there_and_what_a_conversation_mentions_is_not(self):
        self.takes()
        path = self.sends(self.file("plan.pdf"), {"type": "text", "text": "both"}, self.file("cat.png"))
        self.assertEqual([blocks.uri_of(one) for one in self.received[0] if one["type"] in ("image", "resource")], [f"{path}/attachment-1", f"{path}/attachment-2"])
        group, comes = {"platform": "test", "group": "g"}, "earlier messages"
        messages = [{"participant": ADA, "id": str(number), "message": {"blocks": [blocks.text(str(number)), *([self.file("cat.png")] if number % 5 == 0 else [])]}} for number in range(49)]
        self.enters("group_chat", comes, content={"group": group, "messages": messages})
        self.received.clear()
        for node in self.ended[-1].grown:  # or that would handle the next, which is of the same group
            self.do("/Agent/behavior_tree", "remove", node=node)
        self.enters("group_chat", comes, content={"group": group, "messages": [{"participant": BOB, "id": "last", "message": "the last"}]})  # it is about the group
        shown = "".join(one["text"] for one in self.received[0] if one["type"] == "text")
        self.assertGreaterEqual(shown.count("/attachment-1"), 10)
        self.assertIn("the last", shown)
        self.assertEqual([one["type"] for one in self.received[0] if one["type"] != "text"], [])

    def test_without_an_attachment_nothing_is_other_than_before(self):
        given = self.says("the red umbrella")
        self.assertTrue(all(set(entry) - {"kind"} == {"from", "text"} for entry in given))
        self.assertTrue(cause_in(given).splitlines()[-1].startswith('{"participant": {"platform": "test", "account": "ada"}, "sender": {"platform": "test", "account": "ada"}, '
                                                                    '"content": {"blocks": [{"type": "text", "text": "the red umbrella"}]}, '))
        self.assertEqual([part(given, begins) != "" for begins in ("This is a wake", "Programs of objects", "What the program `read` of /App/chat/test:ada gives",
                                                                  "The memory contains", "What caused this wake")], [True] * 5)
        self.assertNotIn("/Agent", programs_in(given))

    def test_one_that_cannot_be_read_leaves_the_link(self):
        self.takes()
        self.store_of_files.read = mock.Mock(side_effect=OSError("the disk"))
        path = self.sends({"type": "text", "text": "look"}, self.file("cat.png"))
        self.assertEqual(self.ended[-1].ended, "done")
        self.assertIn(f"{path}/attachment-1", json.dumps(self.received[0]))
        self.assertEqual(self.of_type("image/png"), [])

    def test_the_content_is_in_the_context_and_nothing_is_read_once_it_is_there(self):
        path, before = "/App/chat/test:ada/1", []

        def gone():
            before.append(self.content("/Agent")["contexts"])
            self.loses(f"{path}/attachment-1")
            self.store_of_files.files.clear()

        self.takes(before=gone)
        self.sends(self.file("cat.png"))
        self.assertEqual([blocks.bytes_of(one) for one in self.of_type("image/png")], [PNG])
        self.assertIn(base64.b64encode(PNG).decode(), json.dumps(before))
        self.assertEqual(self.contexts(), {})

    def test_a_large_one_is_stored_apart_and_goes_with_the_context(self):
        large = PNG + bytes(3_000_000)
        rows = lambda: self.agents._db.execute("SELECT object, LENGTH(value) FROM apart").fetchall()
        during = []
        self.takes(before=lambda: during.append(rows()))
        self.sends(self.file("cat.png", large))
        self.assertEqual(sum(length > 3_000_000 for _, length in during[0]), 1)  # though the tick and the wake have it both
        self.assertEqual(blocks.bytes_of(self.of_type("image/png")[0]), large)
        self.assertEqual([length for _, length in rows() if length > 3_000_000], [])

    def test_what_programs_return(self):
        five = [blocks.text("one"), blocks.of_bytes(PNG, "a.png", "/p"), blocks.of_bytes(KINDS["song.mp3"][1], "s.mp3", "/p"), blocks.link("https://example.org", "there"),
                blocks.of_bytes(PDF, "a.pdf", "/p")]
        with self.w._changing():
            self.w._change(self.w.resolve("/a"), {"permissions": {"*": {"*": True}}, "content": five, "programs": {
                "give": "def run(me, a):\n    return me.content()['content']", "plain": "def run(me, a):\n    return {'n': 1}"}})
        self.takes()
        self.woken(call("/a", "give"), call("/a", "plain"))
        given, plain, _ = calls_in(self.go_context())
        self.assertEqual(context.blocks_of(given), five)
        self.assertEqual(context.blocks_of(plain), [blocks.text('{"result": {"n": 1}}')])

    def go_context(self):
        """The entries of the calls of the last wake."""
        return self.ended[-1].calls

    def test_no_count_of_bytes_is_given_for_a_content(self):
        (self.folder / "own.png").write_bytes(PNG)
        self.takes()
        self.woken(call("/own.png", "read"))
        self.assertNotIn("bytes]", json.dumps(self.received[-1]))


class FittingTests(ContentCase):
    def test_a_kind_that_is_not_taken(self):
        for name in ("clip.mp4", "all.zip", "song.mp3"):
            with self.subTest(name):
                self.takes("image/png")
                path = f"{self.sends(self.file(name))}/attachment-1"
                mime_type, data = KINDS[name]
                link, note, *_ = self.for_attachment()
                self.assertEqual(link, blocks.link(path, name, mime_type, len(data)))
                self.assertEqual(note["text"], f'"{name}", {path}, {mime_type}, {len(data)} bytes. This model does not take content of this kind.')
                self.assertEqual((self.received, self.ended[-1].ended), (self.held, "done"))
                self.assertNotIn(blocks.encoded(blocks.of_bytes(data, name, path)), json.dumps(self.received))
                self.assertNotIn("bytes]", json.dumps(self.received))
        self.assertEqual(self.reads.asked, [])

    def test_text_is_always_given(self):
        self.takes("image/png", embeds=False)
        path = self.sends(self.file("note.txt"), self.file("plan.pdf"))
        texts = [one["text"] for one in self.received[0] if one["type"] == "text"]
        self.assertIn(f'The content of "note.txt", {path}/attachment-1:\ntea at four é', texts)
        self.assertIn("the text of it", texts)
        self.assertEqual({one["type"] for one in self.received[0]}, {"text", "resource_link"})
        self.assertEqual(self.received, self.held)

    def test_what_there_is_no_room_for(self):
        large = PNG + bytes(200_000)
        self.takes(room=350_000)
        self.sends(self.file("cat.png", large), self.file("dog.png", large + b"!"))
        self.assertEqual([blocks.name_of(one) for one in self.of_type("image/png")], ["cat.png"])
        self.assertIn("It is larger than what can be given to this model at once.", self.for_attachment(2)[1]["text"])
        self.assertEqual(self.received, self.held)

    def test_one_in_a_file_that_the_model_can_open(self):
        files = {}

        def put(data, name):
            files[f"file:///x/{len(files) + 1}"] = data
            return f"file:///x/{len(files)}"

        self.takes("image/png", file=put, before=lambda: self.loses("/App/chat/test:ada/1/attachment-1"))
        self.sends(self.file("clip.mp4"))
        link, note, *_ = self.for_attachment()
        self.assertEqual((files[link["uri"]], link["name"]), (KINDS["clip.mp4"][1], "clip.mp4"))
        self.assertTrue(note["text"].startswith('"clip.mp4", /App/chat/test:ada/1/attachment-1, video/mp4, '))
        self.assertTrue(note["text"].endswith("Its content is in the file that the link leads to."))
        self.assertEqual(self.received, self.held)

    def test_what_a_call_returns_is_fitted_before_it_is_given(self):
        (self.folder / "own.mp4").write_bytes(KINDS["clip.mp4"][1])
        self.takes("image/png")
        self.woken(call("/own.mp4", "read"))
        *_, called, link, note = self.received[1]
        self.assertEqual((json.loads(called["text"])["path"], link["uri"], link["mimeType"]), ("/own.mp4", "/own.mp4", "video/mp4"))
        self.assertIn("does not take", note["text"])
        self.assertEqual([one["type"] for one in self.ended[-1].calls[0]["content"]], ["resource_link", "text"])  # and it was so when it was written

    def test_a_content_that_is_no_call_is_something_it_gave(self):
        for reply, said in ((Reply(other=True), True), (Reply(), False)):
            with self.subTest(reply):
                self.stand_in.answer = lambda _given, _stopped, reply=reply: reply
                self.message("hi", {"platform": "test", "account": str(said)})
                self.settled()
                self.assertEqual((self.ended[-1].said, self.content(self.ended[-1].record)["result"]["said"]), (said, said))


class DocumentTests(ContentCase):
    def test_the_text_of_a_document_takes_its_place(self):
        self.takes("image/png")
        path = f"{self.sends(self.file('plan.pdf'))}/attachment-1"
        note, there, link = self.for_attachment()[:3]
        self.assertEqual((note["text"], there["resource"]["text"], link["uri"]), ("read out of plan.pdf by a program", "the text of it", path))
        self.assertEqual(self.received, self.held)
        self.assertNotIn("does not take", json.dumps(self.received))
        self.assertNotIn(base64.b64encode(PDF).decode(), json.dumps(self.received))

    def test_the_object_is_not_asked_for_it(self):
        self.takes("image/png", before=lambda: self.loses("/App/chat/test:ada/1/attachment-1"))
        self.sends(self.file("plan.pdf"))
        self.assertIn("the text of it", json.dumps(self.received))

    def test_with_the_file_itself_where_it_can_be_opened(self):
        files = []
        self.takes("image/png", file=lambda data, _name: files.append(data) or "file:///x/1")
        self.sends(self.file("plan.docx", b"PK\x03\x04 a document"))
        _, there, link, note, *_ = self.for_attachment()
        self.assertEqual((there["resource"]["text"], link["uri"], files), ("the text of it", "file:///x/1", [b"PK\x03\x04 a document"]))
        self.assertIn("in the file", note["text"])

    def test_why_there_is_none(self):
        for reason in ("it has a password", "the program that reads it is not installed: no network", "its encoding is not recognised"):
            with self.subTest(reason):
                self.reads.reason = reason
                self.takes("image/png")
                self.sends(self.file("plan.pdf"))
                self.assertIn(f"No text was read out of it: {reason}.", self.for_attachment()[1]["text"])
                self.assertEqual(self.ended[-1].ended, "done")

    def test_the_bytes_that_a_program_returns(self):
        (self.folder / "own.pdf").write_bytes(PDF)
        self.takes("image/png")
        self.woken(call("/own.pdf", "read"))
        self.assertEqual([one["resource"]["text"] for one in self.received[-1] if one["type"] == "resource"], ["the text of it"])

    def test_others_go_on_while_a_document_is_read(self):
        reading, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        self.reads.before = lambda: (reading.set(), go_on.wait(30))
        self.takes("image/png")
        self.w.event_occurred(EXTERNAL_EVENT, exchanged("chat", "message", participant=ADA, content={"blocks": [self.file("plan.pdf")]}))
        self.assertTrue(reading.wait(10))
        started = time.monotonic()
        self.message("meanwhile", BOB)
        while not self.received and time.monotonic() - started < 10:
            time.sleep(0.01)
        self.assertIn("meanwhile", json.dumps(self.received))
        self.assertEqual(self.w.executions(program="read").__next__().failure, None)
        go_on.set()
        self.settled()
        self.assertEqual(len(self.ended), 2)

    def test_the_model_asks_for_the_text(self):
        path = f"{self.sends(self.file('plan.pdf'))}/attachment-1"
        (self.folder / "own.pdf").write_bytes(PDF)
        self.enters("showcase", "work", participant=ADA, content={"title": "a plan", "kind": "file", "body": PDF, "name": "plan.pdf"})
        for where in (path, "/own.pdf", "/App/showcase/1"):
            with self.subTest(where):
                self.takes()
                wake = self.woken(call(where, READ_AS_TEXT))
                self.assertEqual([blocks.said_in(one) for one in context.blocks_of(wake.calls[0])], [f"read out of {where.rpartition('/')[2] if where == '/own.pdf' else 'plan.pdf'} by a program", "the text of it"])
                self.assertEqual(self.w.unfinished(), [])

    def test_others_go_on_while_the_model_waits_for_it(self):
        reading, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        self.reads.before = lambda: (reading.set(), go_on.wait(30))
        (self.folder / "own.pdf").write_bytes(PDF)
        self.takes()
        self.stand_in.answer = one_after_another(call("/own.pdf", READ_AS_TEXT), self.DOES)
        self.message()
        self.assertTrue(reading.wait(10))
        self.do("/App/probe", "ok", n=5)
        self.assertEqual(self.log(), [5])
        go_on.set()
        self.settled()
        self.assertEqual(blocks.said_in(self.ended[-1].calls[0]["content"][1]), "the text of it")


class SendingTests(ContentCase):
    def link(self, uri, name="own.png"):
        return {"type": "resource_link", "uri": uri, "name": name}

    def test_a_message_with_a_file_of_the_work_directory(self):
        (self.folder / "own.png").write_bytes(PNG)
        path = self.as_agent("/App/chat", "send", participant=ADA, content=[blocks.text("here"), self.link("/own.png", "cat.png")])["result"]
        (self.folder / "own.png").write_bytes(b"another")
        self.assertEqual([one["type"] for one in self.content(path)["content"]["blocks"]], ["text", "resource_link"])
        sent = self.do(f"{path}/attachment-1", "read")
        self.assertEqual((blocks.bytes_of(sent), blocks.name_of(sent)), (PNG, "cat.png"))
        self.assertEqual(self.sent[-1]["content"], self.content(path)["content"])

    def test_words_alone(self):
        for content in ("hello", {"text": "hello"}, [blocks.text("hello")]):
            with self.subTest(content):
                path = self.as_agent("/App/chat", "send", participant=ADA, content=content)["result"]
                self.assertEqual((self.content(path)["content"], self.names(path)), (said("hello"), []))

    def test_an_attachment_and_a_work_go_on_to_another(self):
        first = f"{self.sends(self.file('cat.png'))}/attachment-1"
        self.enters("showcase", "work", participant=ADA, content={"title": "rain", "kind": "image", "body": PNG, "name": "rain.png"})
        for where in (first, "/App/showcase/1"):
            path = self.as_agent("/App/chat", "send", participant=BOB, content=[self.link(where)])["result"]
            self.assertEqual(blocks.bytes_of(self.do(self.names_of(path)[-1], "read")), PNG)

    def names_of(self, path):
        return [f"{path}/{name}" for name in self.names(path)]

    def test_in_every_place(self):
        (self.folder / "own.png").write_bytes(PNG)
        group = {"platform": "test", "group": "g"}
        self.enters("group_chat", "message", participant=ADA, content={"group": group, "message": "hi"})
        post = self.as_agent("/App/moments", "send", content=[self.link("/own.png")])["result"]
        for path in (post, self.as_agent("/App/moments", "comment", post=post, content=[self.link("/own.png")])["result"],
                     self.as_agent("/App/group_chat", "send", group=group, content=[self.link("/own.png")])["result"]):
            with self.subTest(path):
                self.assertEqual(blocks.bytes_of(self.do(f"{path}/attachment-1", "read")), PNG)

    def test_what_the_agent_may_not_read_is_not_sent(self):
        path = self.sends(self.file("cat.png"))
        with self.w._changing():
            obj = self.w.resolve(f"{path}/attachment-1")
            self.w._change(obj, self.w.content(obj) | {"permissions": {"read": {"*": True, self.w.resolve("/Agent").id: False}}})
        before, files = len(self.sent), dict(self.store_of_files.files)
        for program, arguments in (("send", {"participant": BOB, "content": [self.link(f"{path}/attachment-1")]}),):
            with self.assertRaisesRegex(WorldError, "does not let '/Agent' call 'read'"):
                self.as_agent("/App/chat", program, **arguments)
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.as_agent("/Agent", "create", name="mine.png", object=f"{path}/attachment-1")
        (self.folder / "in").mkdir()
        with self.assertRaisesRegex(WorldError, "does not let"):
            self.as_agent("/in", "create", name="mine.png", object=f"{path}/attachment-1")
        with self.assertRaisesRegex(WorldError, "no object"):
            self.as_agent("/App/chat", "send", participant=BOB, content=[self.link("/none")])
        self.assertEqual((len(self.sent), self.store_of_files.files, self.names("/App/chat")), (before, files, ["test:ada"]))
        self.assertFalse((self.folder / "mine.png").exists())


class FileTests(ContentCase):
    def test_an_attachment_as_a_file_of_the_work_directory(self):
        self.takes()
        (self.folder / "in").mkdir()
        path = self.sends(self.file("clip.mp4"), answer=[call("/Agent", "create", name="clip.mp4", object="/App/chat/test:ada/1/attachment-1"),
                                                         call("/in", "create", name="clip.mp4", object="/App/chat/test:ada/1/attachment-1")])
        for file in (self.folder / "clip.mp4", self.folder / "in" / "clip.mp4"):
            self.assertEqual(file.read_bytes(), KINDS["clip.mp4"][1])
        self.assertEqual(len(self.of_type("video/mp4")), 1)  # the one that came with the message, and none by the calls
        self.sends(self.file("cat.png"))
        self.assertEqual(sorted(file.name for file in self.folder.iterdir()), ["clip.mp4", "in"])  # nobody puts anything there but the Agent
        self.assertTrue(path)

    def test_the_program_for_it_is_told_of_if_there_is_an_attachment(self):
        def told_of():
            return programs_in([entry for entry in self.stand_in.asked[-2] if "text" in entry])

        self.sends(self.file("clip.mp4"))
        there = told_of()
        self.assertEqual(list(there["/Agent"]), ["create"])
        self.assertIn("the path of an object, in place of `content`", there["/Agent"]["create"])
        self.assertNotIn("/Agent", programs_in(self.says("only words")))
        self.sends(self.file("clip.mp4"))  # a node that grew writes it too
        self.assertEqual(list(told_of()["/Agent"]), ["create"])


class RecordTests(ContentCase):
    def came(self):
        return [one for name in self.names("/Agent/memory") for one in self.content(f"/Agent/memory/{name}").get("came", ())]

    def test_what_a_record_keeps(self):
        text = "a line of the note. " * 30
        self.takes("image/png")
        path = self.sends(self.file("note.txt", text.encode()), self.file("cat.png"), self.file("plan.pdf"))
        [came] = self.came()
        note, picture, plan, read = came["content"]
        self.assertEqual(note["resource"]["text"], text)
        self.assertEqual((picture["type"], picture["uri"], picture["_meta"]["harness"]["sha256"]), ("resource_link", f"{path}/attachment-2", hashlib.sha256(PNG).hexdigest()))
        self.assertEqual((plan["type"], read["resource"]["uri"], read["resource"]["text"]), ("resource_link", f"{path}/attachment-3", "the text of it"))
        self.assertNotIn(base64.b64encode(PNG).decode(), json.dumps(self.came()))
        self.loses(f"{path}/attachment-1")
        self.loses(f"{path}/attachment-3")
        given = json.dumps(self.stand_in_given("what did it say?"))
        self.assertIn("a line of the note. a line", given)
        self.assertIn("the text of it", given)

    def stand_in_given(self, text):
        self.message(text)
        self.settled()
        return self.received[-1]

    def test_what_a_call_returned(self):
        (self.folder / "own.png").write_bytes(PNG)
        self.takes()
        self.woken(call("/own.png", "read"))
        [record] = [one for name in self.names("/Agent/memory") if (one := self.content(f"/Agent/memory/{name}")).get("result", {}).get("calls")]
        [link] = record["result"]["calls"][0]["content"]
        self.assertEqual((link["type"], link["uri"], link["size"]), ("resource_link", "/own.png", len(PNG)))


class EarlierTests(ContentCase):
    """Contents that a world of an earlier version has."""

    def earlier(self, path, content):
        with self.w._changing():
            obj = self.w.resolve(path)
            self.w._change(obj, self.w.content(obj) | {"content": content})

    def row(self, name):
        return {"id": self.store_of_files.keep(name, "", KINDS[name][1])["id"], "name": name, "type": KINDS[name][0], "size": len(KINDS[name][1])}

    def test_they_become_as_they_are_now(self):
        self.message("one")
        group = {"platform": "test", "group": "g"}
        self.enters("group_chat", "message", participant=ADA, content={"group": group, "message": "two"})
        self.enters("moments", "post", participant=ADA, content={"id": "p", "post": "three"})
        self.enters("moments", "comment", participant=BOB, content="four", object="/App/moments/test:p")
        paths = ["/App/chat/test:ada/1", "/App/group_chat/test:g/1", "/App/moments/test:p", "/App/moments/test:p/1"]
        for path in paths:
            self.earlier(path, {"text": path, "files": [self.row("cat.png"), self.row("plan.pdf")], "more": 1})
        gone = {"id": "gone", "name": "gone.png", "type": "image/png", "size": 3}
        self.earlier(paths[0], {"text": "", "files": [gone]})
        self.settled()
        asked = len(self.ended)
        for component, own in (("chat", paths[:1]), ("group_chat", paths[1:2]), ("moments", paths[2:])):
            happened = self.w.event_occurred(EXTERNAL_EVENT, exchanged(component, IN_BLOCKS, content={"objects": [{"object": path} for path in own]}))
            self.assertTrue(happened.entered, happened.reason)
            [result] = [one.result for one in self.w.executions(happened.executions[0] - 1) if one.path == "/App"]
            self.assertEqual(result["attachments"], [f"{path}/{name}" for path in own for name in self.names(path) if name.startswith("attachment-")])
        self.settled()
        self.assertLessEqual(len(self.ended) - asked, 3)
        for path in paths[1:]:
            content = self.content(path)["content"]
            self.assertEqual((words(content), content["more"], "files" in content, "text" in content), (path, 1, False, False))
            self.assertEqual([blocks.bytes_of(self.do(link["uri"], "read")) for link in blocks.links_in(content)], [PNG, PDF])
        self.assertIn("cannot be got", self.do(f"{paths[0]}/attachment-1", "read")["text"])

    def test_no_participant_brings_it_about(self):
        self.message("one")
        self.earlier("/App/chat/test:ada/1", {"text": "one", "files": []})
        with self.assertLogs("harness_agent.world", "WARNING"):
            value = exchanged("chat", IN_BLOCKS, participant=ADA, content={"objects": [{"object": "/App/chat/test:ada/1"}]})
            self.assertFalse(self.w.event_occurred(EXTERNAL_EVENT, value).entered)




if __name__ == "__main__":
    unittest.main()
