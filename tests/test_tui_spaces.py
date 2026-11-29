"""High-leverage contract tests for TUI first-class Spaces (src/harness/tui/spaces.py)."""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.tui import spaces as spaces_ui
from harness.tui import views as tui_views


class TuiSpacesContractTests(unittest.TestCase):
    def test_verbs_for_thing_respects_single_inheritance_ancestry(self) -> None:
        vocab = {
            "types": {
                "home.thing": {},
                "home.note": {"parent": "home.thing"},
                "home.draft": {"parent": "home.thing"},
            },
            "verbs": {
                "home.archive": {"object": "home.thing", "effect": "change"},
                "home.delete_draft": {"object": "home.draft", "effect": "delete"},
                "home.write_draft": {"effect": "change"},
            },
        }
        names = [name for name, _ in spaces_ui.verbs_for_thing(vocab, {"id": "note:1", "type": "home.note"})]
        self.assertEqual(names, ["home.archive", "home.write_draft"])

    def test_format_outcome_preserves_all_five_states_and_unknown_details(self) -> None:
        text, color = spaces_ui.format_outcome({
            "end": "unknown",
            "seq": 14,
            "reason": {"code": "lab.link_lost", "text": "socket dropped"},
            "known": {"dispatched": True},
            "unconfirmed": ["applied", "persisted"],
            "effects": [{"thing": "item:1"}],
        })
        self.assertEqual(color, "yellow")
        self.assertIn("? unknown #14", text)
        self.assertIn("lab.link_lost: socket dropped", text)
        self.assertIn("dispatched", text)
        self.assertIn("unconfirmed=applied, persisted", text)
        self.assertIn("effects=1", text)

        ref_text, ref_color = spaces_ui.format_outcome({"end": "refused", "reason": {"code": "stale", "text": "outdated"}})
        self.assertEqual(ref_color, "#ff8700")
        self.assertIn("⊘ refused", ref_text)
        self.assertIn("stale: outdated", ref_text)

    def test_record_rows_distinguish_owner_and_agent_presences(self) -> None:
        rows, _ = spaces_ui.record_rows(
            [
                {"seq": 1, "source": "presence/p-agent", "type": "home.pinned", "data": {"title": "A"}},
                {"seq": 2, "source": "presence/p-owner", "type": "home.pinned", "data": {"title": "B"}},
            ],
            owner_presence="p-owner",
            agent_presence="p-agent",
        )
        self.assertIn("owner", rows[0])
        self.assertIn("#2", rows[0])
        self.assertIn("agent", rows[1])
        self.assertIn("#1", rows[1])

    def test_parse_quick_act_generic_and_boundary_errors(self) -> None:
        parsed = spaces_ui.parse_quick_act('act lab lab.put item:alpha \'{"name":"alpha","value":"v1"}\'')
        self.assertEqual(parsed, {
            "op": "act",
            "place": "lab",
            "verb": "lab.put",
            "object": "item:alpha",
            "args": {"name": "alpha", "value": "v1"},
        })
        # Regression: raw unquoted JSON with spaces must not lose its double quotes
        raw_parsed = spaces_ui.parse_quick_act(
            'act home home.pin container:board {"title":"TUI Pinned Note","body":"From real ConPTY TUI"}'
        )
        self.assertEqual(raw_parsed, {
            "op": "act",
            "place": "home",
            "verb": "home.pin",
            "object": "container:board",
            "args": {"title": "TUI Pinned Note", "body": "From real ConPTY TUI"},
        })
        self.assertIsNone(spaces_ui.parse_quick_act("home"))
        with self.assertRaises(ValueError):
            spaces_ui.parse_quick_act('act lab lab.put "[1,2]"')

    def test_spaces_view_interactive_flow_connect_inspect_act_and_open_chat(self) -> None:
        calls = []

        class _FakeClient:
            def get(self, route, **q):
                calls.append(("GET", route, q))
                if route == "space" and q.get("op") == "list":
                    return {
                        "places": [{"id": "lab", "title": "Lab", "online": True, "seq": 3, "proactive": "off", "system": False}],
                        "available_spaces": [],
                    }
                if route == "space" and q.get("op") == "state":
                    return {
                        "place": "lab",
                        "title": "Lab",
                        "online": True,
                        "proactive": "off",
                        "owner_mode": "owner",
                        "owner_presence": "p-owner",
                        "agent_presence": "p-agent",
                        "capabilities": {"edit": {"changes": ["set"]}},
                        "vocabulary": {
                            "types": {"lab.item": {}},
                            "verbs": {
                                "lab.put": {
                                    "line": "Put item",
                                    "effect": "change",
                                    "params": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
                                }
                            },
                        },
                        "observation": {
                            "seq": 3,
                            "structure": {"things": [{"id": "item:a", "type": "lab.item", "name": "a"}], "relations": []},
                            "forms": {"text": {"data": "items=1"}},
                        },
                        "record": [],
                    }
                return {}

            def post(self, route, body):
                calls.append(("POST", route, body))
                if route == "space" and body.get("op") == "act":
                    return {"outcome": {"end": "done", "seq": 4, "result": {"id": "item:b"}}}
                if route == "space" and body.get("op") == "chat":
                    return {"place": "lab", "chat": "place-lab"}
                return {}

        opened_chats = []
        notes = []
        browse_answers = iter([
            ("enter", 0),   # enter 'lab' from list
            ("v", 1),       # run verb inside 'lab'
            ("c", 1),       # open chat for 'lab' (exits to chat)
        ])

        async def _fake_browse(*a, **kw):
            return next(browse_answers, None)

        async def _fake_choose(*a, **kw):
            return 0

        async def _fake_ask(*a, **kw):
            return "beta"

        with mock.patch.object(tui_views, "browse", side_effect=_fake_browse), \
             mock.patch.object(tui_views, "choose", side_effect=_fake_choose), \
             mock.patch.object(tui_views, "ask", side_effect=_fake_ask):
            asyncio.run(spaces_ui.spaces_view(
                _FakeClient(),
                note=lambda msg, style=None: notes.append((msg, style)),
                open_chat=lambda cid, title: opened_chats.append((cid, title)),
            ))

        act_calls = [c for c in calls if c[0] == "POST" and c[1] == "space" and c[2].get("op") == "act"]
        self.assertEqual(len(act_calls), 1)
        self.assertEqual(act_calls[0][2]["verb"], "lab.put")
        self.assertEqual(act_calls[0][2]["args"], {"name": "beta"})
        self.assertEqual(act_calls[0][2]["basis"], 3)
        self.assertEqual(opened_chats, [("place-lab", "Lab")])
        self.assertTrue(any("✓ done #4" in m for m, _ in notes))


if __name__ == "__main__":
    unittest.main()
