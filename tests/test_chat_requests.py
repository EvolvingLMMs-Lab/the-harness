"""What the routes of the chat make of a request: the text around what was found, and a conversation that is named by something that is no name."""

from __future__ import annotations

from test_life_chat import TalkCase  # first: it finds the packages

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
