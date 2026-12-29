"""What an agent had in files before its world had it comes into the world once: what was said, the persona files and the memory. The files are
written here as the earlier versions wrote them; the lives, the service and the routes are the real ones, and the model is a `StandIn`."""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import time
from unittest import mock

from said import words
from test_life_agent import AgentCase, answers  # first: it finds the packages
from test_life_chat import AGENT, PERSON
from test_life_exchange import on_host
from test_life_world import until
from test_world_agent_wake import cause_in

from earlier_agent import earlier_world
from harness_agent import host
from harness_agent.app import exchanged
from harness_agent.memory.state import STORAGE, Identity, save
from harness_agent.runtime import earlier_files, life_chat
from harness_agent.runtime.life_world import _LifeWorldMixin
from harness_agent.runtime.world_exchange import USER
from harness_agent.world.programs import size_of

THEN = 1_790_000_000.0  # when the first thing was said
LIN = {"platform": "echo", "account": "u1"}
MAIN_PATH = f"/App/{PERSON}"


class EarlierFilesCase(AgentCase):
    def setUp(self):
        super().setUp()
        self.identity = Identity("cy")
        self.folder = self.identity.directory

    def said(self, chat, *rows, log=False, **meta):
        """Records of a conversation, a second apart: `(event, fields)`. With `log` they are in the file from before the database."""
        folder = self.folder / "sessions" / chat
        folder.mkdir(parents=True, exist_ok=True)
        save(folder / "meta.json", {"kind": "main" if chat == "main" else "new", "title": chat} | meta)
        records = [{"seq": seq, "event": event, "time": THEN + seq} | fields for seq, (event, fields) in enumerate(rows, 1)]
        if log:
            (folder / "events.jsonl").write_text("".join(json.dumps(one) + "\n" for one in records), encoding="utf-8")
            return
        with contextlib.closing(self.database()) as database, database:
            database.executemany("INSERT INTO records VALUES (?, ?, ?, ?, ?)",
                                 [(chat, one["seq"], one["event"], one["time"], json.dumps(one)) for one in records])

    def database(self):
        database = sqlite3.connect(self.folder / "sessions" / "chats.db")
        database.execute("PRAGMA journal_mode=WAL")
        database.execute("CREATE TABLE IF NOT EXISTS records (chat TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, time REAL, "
                         "payload TEXT NOT NULL, PRIMARY KEY (chat, seq))")
        database.execute("CREATE TABLE IF NOT EXISTS migrated_legacy (chat TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL)")
        return database

    def entry_of_the_memory(self, key, text, at, folder="memory", **fields):
        file = self.folder / folder / f"{key}.md"
        file.parent.mkdir(parents=True, exist_ok=True)
        head = {"key": key, "scope": "private", "source": "owner", "updated": at + 5, "recorded_at": at} | fields
        file.write_text("---\n" + "".join(f"{name}: {json.dumps(value)}\n" for name, value in head.items()) + f"---\n{text}\n", encoding="utf-8")

    def persona(self, name, text):
        (self.folder / name).write_text(f"# {name[:-3].title()}\n\n<!-- Edit freely. -->\n\n{text}\n", encoding="utf-8")

    def all_of_it(self):
        self.said("main",
                  ("user", {"text": "look", "from_owner": True, "files": [{"id": "f1", "name": "a.txt", "mime": "text/plain", "type": "text/plain",
                                                                          "size": 5, "url": "/x"}]}),
                  ("model_request", {"message_count": 3}), ("action", {"verb": "folder.read", "args": {"text": "a call"}}),
                  ("outcome", {"verb": "folder.read", "end": "done", "result": "a result"}),
                  ("event", {"kind": "folder.changed", "place": "p", "data": {"text": "a change"}}),
                  ("reply", {"text": "I see", "reasoning": "a thought"}), ("done", {"note": "quiet"}),
                  ("user", {"text": "handed on", "from_owner": False, "delegated": True}),
                  ("user", {"text": "thanks", "from_owner": True}), ("reply", {"text": "any time"}))
        files = self.folder / "sessions" / "main" / "files"
        files.mkdir()
        (files / "f1-a.txt").write_bytes(b"hello")
        save(files / "index.json", [{"id": "f1", "name": "a.txt", "size": 5, "mime": "text/plain", "type": "text/plain", "file": "f1-a.txt"}])
        self.said("chat-1", ("user", {"text": "elsewhere"}), ("reply", {"text": "elsewhere too"}))
        came = {"chat": "private:u1", "from": "echo:u1", "name": "Lin", "message": "m1", "text": "hi"}
        self.said("place-echo-private-u1",
                  ("event", {"kind": "echo.message", "place": "echo", "source": "outside", "data": came}), ("reply", {"text": "hello"}),
                  ("action", {"verb": "echo.reply", "args": {"text": "hello"}}), ("outcome", {"verb": "echo.reply", "end": "failed", "reason": "offline"}),
                  ("event", {"kind": "echo.edited", "place": "echo", "data": came | {"text": "edited"}}), ("reply", {"text": "again"}),
                  ("event", {"kind": "echo.sent", "own": True, "data": {"chat": "private:u1", "message_id": "s1", "text": "again"}}),
                  ("event", {"kind": "echo.sent", "own": True, "data": {"chat": "private:u1", "message_id": "s2", "text": "from elsewhere"}}),
                  kind="place", place="echo", thing="private:u1")
        self.said("place-echo-group-g", ("event", {"kind": "echo.message", "data": came | {"chat": "group:g"}}), kind="place", place="echo", thing="group:g")
        self.persona("SOUL.md", "Dry humour.")
        self.persona("USER.md", "Lives in Lyon.")
        self.entry_of_the_memory("editor", "Uses Helix.", THEN + 50)
        self.entry_of_the_memory("birthday", "12 March.", THEN)
        self.entry_of_the_memory("job", "A bakery.", THEN, "memory/archive")
        self.entry_of_the_memory("tea", "Likes tea.", THEN, status="proposed")
        self.entry_of_the_memory("salary", "A secret.", THEN, visibility="private")
        self.entry_of_the_memory("health", "", THEN, outline="Was ill.", sealed_payload="A secret.")

    TEXTS = [(1, "user", "look", THEN + 1), (2, "reply", "I see", THEN + 6), (3, "user", "thanks", THEN + 9), (4, "reply", "any time", THEN + 10)]

    def files(self):
        return {file: hashlib.sha256(file.read_bytes()).digest() for name in ("sessions", "memory") for file in (self.folder / name).rglob("*")
                if file.is_file()} | {file: file.read_bytes() for file in self.folder.glob("*.md")}

    def opened(self):
        life = self.service.life("cy")
        self.settled(life)
        return life

    def main(self, **body):
        return [(row["seq"], row["event"], row["text"], row["time"]) for row in self.ask("chat", identity="cy", **body)["records"]]

    def ticks_for(self, life, what):
        return [one for one in self.records(life, program="measure") if what in {item["what"] for item in one.arguments["came"]}]

    def remembered(self, life):
        return [(one["text"], one["time"]) for one in life.world_gives("/Agent/memory", "find", limit=100)["records"][::-1] if "text" in one]


class BroughtTests(EarlierFilesCase):
    def test_what_there_was_is_in_the_world(self):
        self.all_of_it()
        before = self.files()
        life = self.opened()
        self.assertEqual(self.main(), self.TEXTS)
        page = self.ask("chat", identity="cy")
        self.assertEqual((page["records"][0]["files"], page["meta"]["unread"]), ([{"id": "f1", "name": "a.txt", "type": "text/plain", "size": 5}], 0))
        self.assertEqual(life.chats.attachments(["f1"])[0]["file"], "f1-a.txt")
        self.assertEqual(self.names(life, "/App/chat"), [PERSON.removeprefix("chat/"), "harness:ada", "harness:bo"])  # and what was said by way of a platform is in what is there for it, though nothing connects it now
        self.assertEqual(self.content(life, "/App/echo")["state"], "disconnected")
        self.assertEqual(self.talk(life, "echo/private:u1"), [(LIN, "hi", "received"), (AGENT, "hello", "not sent"), (AGENT, "again", "sent"),
                                                           (AGENT, "from elsewhere", "sent")])
        self.assertEqual([row["title"] for row in self.ask("chats", identity="cy")["chats"]], ["Main conversation", "Echo · Lin", "ada", "bo"])

        about = (self.folder / "USER.md").stat().st_mtime
        now = self.remembered(life)[-1][1]
        self.assertEqual(self.remembered(life), [("birthday:\n12 March.", THEN), ("editor:\nUses Helix.", THEN + 50),
                                                 ("About the owner:\nLives in Lyon.", about), ("Dry humour.", now)])
        self.assertEqual([one["text"] for one in life.world_gives("/Agent/memory", "find", text="helix")["records"]], ["editor:\nUses Helix."])
        for context in life.given_ask.asked:
            self.assertIn("Dry humour.", context[1]["text"])  # after what always holds
            self.assertEqual(["Helix" in entry["text"] for entry in context if entry.get("text", "").startswith("The memory contains ")], [True])
        for word in ("secret", "salary", "ill.", "tea", "bakery"):
            self.assertEqual(life.world_gives("/Agent/memory", "find", text=word)["records"], [], word)
        [kept] = self.ticks_for(life, "external event chat/kept")
        self.assertEqual(sum("chat/kept" in cause_in(context) for context in life.given_ask.asked), 1)
        # With the signals of the conversations and the messages; what a message contains comes with it.
        [there] = self.ticks_for(life, "external event echo/kept")
        self.assertEqual([len(one.arguments["came"]) + len(one.arguments["rest"]) for one in (kept, there)], [1 + 4, 1 + 4])  # the conversation with the person was there when the world began, and the second event is about the conversation itself

        life.given_ask.answer = lambda context, *more: answers("new")([context[0], next(one for one in context if "What caused" in one.get("text", "")),
                                                                       *(one for one in context if one["from"] == "call")], *more)
        self.ask("say", identity="cy", text="now")
        self.assertTrue(until(lambda: len(self.main()) == 6))
        self.assertEqual([row[:3] for row in self.main()], [row[:3] for row in self.TEXTS] + [(5, "user", "now"), (6, "reply", "new")])
        self.settled(life)
        self.service.close_life("cy")

        life = self.opened()
        self.assertEqual((len(self.main()), len(self.ticks_for(life, "external event chat/kept")), len(self.remembered(life))), (6, 1, 4))
        self.assertEqual(self.files(), before)

    def test_a_platform_that_hands_on_again_what_was_said_then(self):
        self.all_of_it()
        life = self.opened()
        self.connected(life)
        life.tell("echo", self.entry("private:u1", "hi", "m1"))
        life.tell("echo", self.entry("private:u1", "more", "m2"))
        self.settled(life)
        self.assertEqual([text for _, text, _ in self.talk(life, "echo/private:u1")], ["hi", "hello", "again", "from elsewhere", "more"])

    def test_only_a_part_of_it_or_nothing(self):
        for name, there in (("nothing", lambda: None), ("SOUL.md", lambda: self.persona("SOUL.md", "Dry humour.")),
                            ("USER.md", lambda: self.persona("USER.md", "Lives in Lyon.")), ("empty", lambda: self.persona("SOUL.md", "")),
                            ("memory", lambda: self.entry_of_the_memory("a", "b", THEN)), ("no database", lambda: self.said("main", log=True))):
            with self.subTest(name):
                self.service.close_life("cy")
                Identity("cy")
                there()
                life = self.opened()
                self.assertEqual((self.main(), self.ticks_for(life, "external event chat/kept")), ([], []))
                self.assertEqual(len(self.remembered(life)), int(name in ("SOUL.md", "USER.md", "memory")))
                self.service.close_life("cy")
                host.state.delete("cy")

    def test_a_text_the_agent_was_given_counts_more_than_the_persona_file(self):
        self.persona("SOUL.md", "Dry humour.")
        self.identity.begin_with(text="Warm.")
        self.assertEqual([text for text, _ in self.remembered(self.opened())], ["Warm."])

    def test_the_file_from_before_the_database_and_what_is_only_in_its_log(self):
        self.said("main", ("user", {"text": "in both"}), ("reply", {"text": "in the file only"}), log=True)
        holding = self.database()  # as long as it is open what is written stays in the log
        self.addCleanup(holding.close)
        self.said("main", ("user", {"text": "as the database has it"}))
        self.assertGreater((self.folder / "sessions" / "chats.db-wal").stat().st_size, 0)
        self.opened()
        self.assertEqual([row[2] for row in self.main()], ["as the database has it", "in the file only"])
        holding.close()
        self.service.close_life("cy")
        file = (self.folder / "sessions" / "main" / "events.jsonl").stat()
        with contextlib.closing(self.database()) as database, database:  # it has taken the file in, and lacks what was taken back since
            database.execute("INSERT INTO migrated_legacy VALUES ('main', ?, ?)", (file.st_size, file.st_mtime_ns))
        self.assertEqual([one["content"]["text"] for one in earlier_files.conversations(self.folder)[0]["messages"]], ["as the database has it"])


class OnceTests(EarlierFilesCase):
    def test_cut_short_before_or_after_it_entered(self):
        self.all_of_it()
        real = life_chat.save

        def cut(file, value):
            if file.name == life_chat.BROUGHT:
                raise OSError("cut")
            real(file, value)

        said = self.told()
        with mock.patch.object(life_chat.LifeChat, "_keep", side_effect=OSError("cut")):
            self.opened()
        self.assertEqual(self.main(), [])
        self.service.close_life("cy")
        with mock.patch.object(life_chat, "save", cut):
            self.opened()
        self.assertEqual(self.main(), self.TEXTS)
        self.service.close_life("cy")
        self.assertEqual(len([one for one in said() if "what was said before" in one]), 2)
        life = self.opened()
        self.assertEqual((self.main(), len(self.names(life, "/App/echo/private:u1"))), (self.TEXTS, 4))
        self.assertEqual((len(self.ticks_for(life, "external event chat/kept")), self.ask("chat", identity="cy")["meta"]["unread"]), (1, 0))

    def test_more_than_one_event_can_bring(self):
        """It comes in several, each of which is one tick, and is all there once also if that is cut short between two of them."""
        self.all_of_it()
        said, entered = self.told(), []

        def parts(cut=None):
            def event(life, value, **given):
                if value["kind"] == "kept":
                    if len(entered) == cut:
                        raise OSError("cut")
                    entered.append(value)
                return occurs(life, value, **given)

            occurs = _LifeWorldMixin._world_event
            return mock.patch.object(_LifeWorldMixin, "_world_event", event)

        def brought():
            return sum(len(one["messages"]) for value in entered for one in value["content"].get("conversations", [value["content"]]))

        small = mock.patch.multiple(life_chat, VALUE_SIZE=120, TOGETHER=12)
        with small, parts(cut=2):
            life = self.opened()
        self.assertEqual((len(entered), len(self.ticks_for(life, "external event echo/kept"))), (2, 2))
        self.assertTrue(any("cut" in one for one in said()))
        there = brought()
        self.assertTrue(0 < there < 8, there)
        self.service.close_life("cy")
        with small, parts():
            life = self.opened()
        self.assertEqual((self.main(), [text for _, text, _ in self.talk(life, "echo/private:u1")]), (self.TEXTS, ["hi", "hello", "again", "from elsewhere"]))
        self.assertGreater(len(entered), 2)
        self.assertEqual(brought(), 8)
        self.assertEqual(sum(len(self.ticks_for(life, f"external event {where}/kept")) for where in ("chat", "echo")), len(entered))
        self.assertTrue(all(size_of(value) <= 120 for value in entered))
        self.assertEqual(self.ask("chat", identity="cy")["meta"]["unread"], 0)

        self.service.close_life("cy")
        (self.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        entered.clear()
        with small, parts(cut=1):
            self.opened()
        self.service.close_life("cy")
        with small, parts():
            life = self.opened()
        self.assertEqual((self.main(), len(self.names(life, "/App/echo/private:u1"))), (self.TEXTS, 4))

    def test_a_world_that_has_the_last_messages_already(self):
        """The version before this one had what was said both in its files and in the world, whose Agent becomes the present one."""
        self.all_of_it()
        with earlier_world(self.identity, lambda: THEN + 8.5) as (world, _):
            world.event_occurred("external event", exchanged("chat", "message", participant=on_host(USER), content={"text": "thanks"}))
        with earlier_world(self.identity, lambda: THEN + 12) as (world, start):
            start.call("/App/chat", "send", {"participant": on_host(USER), "content": {"text": "any time"}})
            start.call("/App/chat", "send", {"participant": on_host(USER), "content": {"text": "any time"}})  # once more, and no file has it
        life = self.opened()
        self.assertEqual([(text, id.rpartition("/")[2]) for text, id in ((row["text"], row["id"]) for row in self.ask("chat", identity="cy")["records"])],
                         [("look", "4"), ("I see", "5"), ("thanks", "1"), ("any time", "2"), ("any time", "3")])
        self.assertEqual([row["seq"] for row in self.ask("chat", identity="cy", before="4", limit="2")["records"]], [2, 3])
        self.assertEqual(self.remembered(life)[-1][0], "Dry humour.")
        self.assertEqual(len(self.ticks_for(life, "external event chat/kept")), 1)
        self.assertEqual(self.ask("chat", identity="cy")["meta"]["unread"], 0)
        with life._world_lock:
            life.world.event_occurred("external event", exchanged("chat", "message", participant=on_host("bo"), content={"text": "hi"}))
        self.ask("say", identity="cy", text="now")
        read = life.world_gives("/App/chat", "read", participant=on_host(USER), limit=3)
        self.assertEqual(([(one["number"], words(one["content"])) for one in read["messages"]], read["before"]),
                         ([(2, "any time"), (3, "any time"), (6, "now")], 2))
        read = life.world_gives("/App/chat", "read", participant=on_host(USER), before=read["before"])
        self.assertEqual(([one["number"] for one in read["messages"]], read["before"]), ([4, 5, 1], None))
        [hit] = life.world_chat.find("look", 5)
        self.assertEqual(hit["seq"], 1)

    def test_what_the_owner_said_by_a_platform_is_there_once(self):
        """It was in the main conversation of the files, and in the world with the account it came from."""
        data = {"chat": "private:own", "from": "echo:own", "message": "m1", "text": "from my phone", "owner": True}
        self.said("main", ("user", {"text": "hi"}), ("event", {"kind": "echo.message", "place": "echo", "data": data}),
                  ("user", {"text": "from my phone", "channel": "echo"}))
        with earlier_world(self.identity, lambda: THEN + 2) as (world, _):
            said = exchanged("chat", "message", participant={"platform": "echo", "account": "own"}, content={"text": "from my phone"})
            world.event_occurred("external event", said)
        life = self.opened()
        self.assertEqual([row[2] for row in self.main()], ["hi"])
        self.assertEqual((len([one for one in self.names(life, "/App/chat/echo:own") if one.isdecimal()]), self.names(life, "/App/echo/private:own")), (1, []))  # which goes on here with the next word

    def test_it_waits_with_what_comes_while_the_world_is_stopped(self):
        self.all_of_it()
        save(self.folder / "life-state.json", {"paused": True, "paused_since": time.time()})
        life = self.opened()
        self.ask("say", identity="cy", text="meanwhile")
        self.assertEqual(self.main(), [])
        life.resume()
        self.settled(life)
        self.assertEqual([row[2] for row in self.main()], [row[2] for row in self.TEXTS] + ["meanwhile"])
        self.assertEqual([one["id"].rpartition("/")[2] for one in self.ask("chat", identity="cy")["records"]], ["1", "2", "3", "4", "5"])

    def test_a_world_that_was_put_aside_has_it_too(self):
        self.all_of_it()
        self.opened()
        self.ask("say", identity="cy", text="now")
        self.settled(self.service.life("cy"))
        self.service.close_life("cy")
        (self.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        self.told()
        life = self.opened()
        self.assertEqual(self.ask("chat", identity="cy")["meta"]["earlier"], 5)
        self.assertEqual([row[2] for row in self.main()], [row[2] for row in self.TEXTS] + ["now"])
        self.assertEqual([text for text, _ in self.remembered(life)][-1], "Dry humour.")


class AboutTests(EarlierFilesCase):
    """Messages about a workspace, in a conversation that has what was said before."""

    def workspace(self, name="papers"):
        folder = self.root / name
        folder.mkdir()
        return self.ask("workspaces", identity="cy", action="connect", place={"folder": str(folder)})["workspace"]["workspace"]

    def about(self, path, **body):
        page = self.ask("chat", identity="cy", about=path, **body)
        return [(row["seq"], row["text"]) for row in page["records"]], page["has_more"], page.get("newest_seq")

    def test_what_is_about_a_workspace_and_what_was_said_before(self):
        self.all_of_it()
        life = self.opened()
        self.assertEqual(self.main(), self.TEXTS)
        path = self.workspace()
        for text, about in (("one", {"about": path}), ("two", {}), ("three", {"about": path})):
            self.ask("say", identity="cy", text=text, **about)
        whole = [*(row[:3] for row in self.TEXTS), (5, "user", "one"), (6, "user", "two"), (7, "user", "three")]

        def as_it_is():
            self.assertEqual([row[:3] for row in self.main()], whole)
            self.assertEqual(self.about(path), ([(5, "one"), (7, "three")], False, 7))
            self.assertEqual(self.about(path, limit="1"), ([(7, "three")], True, 7))
            self.assertEqual(self.about(path, limit="1", before="7"), ([(5, "one")], False, 6))
            self.assertEqual(self.about(path, after="5"), ([(7, "three")], False, 7))
            self.assertEqual([hit["seq"] for hit in self.service.life("cy").world_chat._find(MAIN_PATH, "e", 9, path)], [7, 5])
            self.assertEqual([row["chat"] for row in self.ask("chats", identity="cy", about=path)["chats"]], ["main"])

        as_it_is()
        self.settled(life)
        self.service.close_life("cy")
        life = self.opened()
        as_it_is()

        # More comes in that was said before all this or between it, when it is known already what the messages are about.
        said = [{"sender": on_host(USER), "content": {"text": text} | about, "time": when, "state": "received"} for text, when, about in (
            ("first of all", 1.0, {"about": path}), ("and then", 2.0, {}),
            ("in between", (self.content(life, f"{MAIN_PATH}/5")["time"] + self.content(life, f"{MAIN_PATH}/6")["time"]) / 2, {"about": path}))]
        life.in_turn(lambda: life.world_chat._keep([{"participant": on_host(USER), "messages": said}]))
        self.assertTrue(until(lambda: life.world_chat.last("main") == 10))
        self.settled(life)
        self.assertEqual([row[2] for row in self.main()], ["first of all", "and then", *(row[2] for row in self.TEXTS), "one", "in between", "two", "three"])
        found = [(1, "first of all"), (7, "one"), (8, "in between"), (10, "three")]
        self.assertEqual(self.about(path), (found, False, 10))
        self.assertEqual(self.about(path, limit="2", before="10"), (found[1:3], True, 9))
        self.assertEqual(self.ask("chat", identity="cy", about=path)["meta"]["earlier"], 7)
        self.ask("say", identity="cy", text="four", about=path)
        found.append((11, "four"))
        self.assertEqual(self.about(path), (found, False, 11))

        self.settled(life)
        self.service.close_life("cy")
        (self.identity.world_storage / "world.db").write_bytes(b"this is no database" * 100)
        self.told()
        real = life_chat.LifeChat._keep
        with mock.patch.object(life_chat.LifeChat, "_keep", side_effect=OSError("cut")):
            self.opened()  # what is not brought now is with the next opening: the folder that was put aside is still named
        self.service.close_life("cy")
        save(self.identity.world_storage / "to-bring.json", next(self.identity.world_directory.glob(f"{STORAGE}-unreadable-*")).name)
        self.assertIs(life_chat.LifeChat._keep, real)
        life = self.opened()
        self.assertEqual((len(self.names(life, "/App/terminal")), self.about(path)), (1, (found, False, 11)))
        self.assertEqual([row[2] for row in self.main()][:3], ["first of all", "and then", "look"])


del AgentCase


if __name__ == "__main__":
    import unittest

    unittest.main()
