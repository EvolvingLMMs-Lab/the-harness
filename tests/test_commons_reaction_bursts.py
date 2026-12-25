"""A burst can be compact in the prompt without changing the underlying events."""
from __future__ import annotations

import unittest

from harness_agent.places.chats import compact_commons_reactions


def _tap(**fields):
    data = {"room": "lounge", "sender": "a", "message_id": "m", "reaction": "tap", **fields}
    return {"kind": "commons.reaction", "place": "commons", "time": 10, "data": data}


def _message(text="stop"):
    return {"kind": "commons.message", "place": "commons", "time": 10,
            "data": {"room": "lounge", "id": "s", "sender": "b", "text": text}}


class ReactionBudgetTests(unittest.TestCase):
    def test_mixed_formats_prefer_version_then_explicit_state_before_clock(self):
        removed = _tap(active=False, reaction_rev=2, time=1)
        legacy = _tap(time=99)
        explicit = _tap(active=False, time=2)
        restored = _tap(active=True, reaction_rev=3, time=0)
        for winner, other in (
            (removed, legacy), (removed, _tap(active=True, time=99)),
            (removed, _tap(active=True, reaction_rev=1)), (explicit, legacy),
            (restored, removed), (restored, legacy),
        ):
            for pair in ([winner, other], [other, winner]):
                with self.subTest(pair=pair):
                    self.assertEqual(compact_commons_reactions(pair, limit=1), [winner])
        unversioned_add = _tap(active=True, time=1)
        self.assertEqual(compact_commons_reactions([explicit, unversioned_add]), [unversioned_add])
        self.assertEqual(compact_commons_reactions([unversioned_add, explicit]), [explicit])
        self.assertEqual(compact_commons_reactions([removed, _message(), legacy]), [removed, _message(), legacy])

    def test_text_survives_every_position_and_small_budget(self):
        taps = [_tap() for _ in range(566)]
        message = _message()
        for i in range(len(taps) + 1):
            events = taps[:i] + [message] + taps[i:]
            for limit in (1, 2, 3):
                rows = compact_commons_reactions(events, limit=limit)
                self.assertIn(message, rows, (i, limit))
                self.assertEqual(len(rows), min(limit, 1 + bool(i) + (i < len(taps))))
                self.assertTrue(all("count" not in r["data"] for r in rows))
                if i < len(taps) and limit > 1:
                    self.assertIs(rows[-1], taps[-1])

    def test_interleaved_senders_and_state_changes_keep_separate_targets_and_text(self):
        run = [_tap(sender=sender, time=i) for i in range(200) for sender in ("a", "b")]
        rows = compact_commons_reactions([_message("first"), *run, _message("last")])
        self.assertEqual(rows, [_message("first"), *run[-2:], _message("last")])
        self.assertEqual(compact_commons_reactions([*run, _message(), *run], limit=1), [_message()])
        self.assertEqual(compact_commons_reactions([_tap(time=5), _tap(time=5, name="new"),
                                                   _tap(time=None), _tap(time=1)]), [_tap(time=5, name="new")])
        removed = _tap(active=False, reaction_rev=2, time=1)
        added = _tap(active=True, reaction_rev=1, time=2)
        self.assertEqual(compact_commons_reactions([added, removed, added]), [removed])
        self.assertEqual(compact_commons_reactions([added, _message(), removed]), [added, _message(), removed])
        other = _tap(sender="a", message_id="other")
        self.assertEqual(compact_commons_reactions([_tap(), other, _tap()]), [other, _tap()])

    def test_multiple_messages_keep_their_original_tail_when_over_budget(self):
        a, b, c = _message("one"), _message("two"), _message("three")
        events = [a, _tap(), b, _tap(), c, _tap()]
        self.assertEqual(compact_commons_reactions(events, limit=2), [b, c])
        self.assertEqual(compact_commons_reactions(events, limit=0), [])
        self.assertEqual(compact_commons_reactions([], limit=1), [])
