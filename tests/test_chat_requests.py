"""What the routes of the chat make of a request: the text around what was found, and a conversation that is named by something that is no name."""

from __future__ import annotations

from test_life_chat import PERSON, TalkCase  # first: it finds the packages

from harness.sdk import Problem
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life_chat import around


class FoundTests(TalkCase):
    def test_the_text_around_the_place(self):
        self.assertEqual(around("start KITE", "kite"), "start KITE")
        self.assertEqual(around("ß" * 30 + " KITE", "kite"), "…" + "ß" * 23 + " KITE")  # each ß is two letters where it is searched
        self.assertEqual(around("x" * 30 + " Straße " + "y" * 90, "strasse"), "…" + "x" * 23 + " Straße " + "y" * 79)
        self.assertEqual(around("İ" * 30 + " end", "end"), "…" + "İ" * 23 + " end")
        self.assertIsNone(around("start", "kite"))

    def test_a_message_is_found_with_what_was_searched(self):
        self.say("ß" * 30 + " KITE")
        self.assertEqual([hit["text"] for hit in self.ask("find", q="kite")["messages"]], ["…" + "ß" * 23 + " KITE"])
        self.assertEqual([row["match"] for row in self.ask("chats", q="kite")["chats"]], ["…" + "ß" * 23 + " KITE"])


class NamedTests(TalkCase):
    def test_what_is_no_name_of_a_conversation_is_refused(self):
        for chat in (42, 0, [], ["a", "b"], {}, False, "  "):
            for route, more in (("say", {"text": "hi"}), ("dialogue", {"text": "hi"}), ("chat", {}), ("stop", {}), ("opened", {}),
                                ("attach", {"name": "a.txt", "data": "VGVzdA=="}), ("chats", {"action": "hide"})):
                with self.subTest(chat=chat, route=route), self.assertRaises(Problem) as refused:
                    self.ask(route, chat=chat, **more)
                self.assertEqual(refused.exception.code, "bad_request")
        self.assertEqual((self.talk(self.ada, PERSON), self.ask("chat")["waiting"]), ([], []))  # nothing of it is in the main one

    def test_none_is_the_main_one(self):
        for chat in (None, "", MAIN, [MAIN]):
            with self.subTest(chat=chat):
                self.assertEqual((self.say(chat=chat)["chat"], self.ask("chat", chat=chat)["chat"]), (MAIN, MAIN))
