"""TUI contract tests for per-identity & global default reasoning effort
and model options (`agent.reasoning_effort`, `agent.model_options`, `model.model_options`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness import settings as core_settings
from harness.tui import settings as tui_settings


class TuiEffortAndModelOptionsTests(unittest.TestCase):
    def test_tui_shown_and_interactive_pickers_for_effort_and_model_options(self):
        desc = core_settings.described()
        self.assertEqual(tui_settings.shown(desc["model"]["model_options"], {}, "en"), "Default")
        self.assertEqual(tui_settings.shown(desc["model"]["model_options"], {}, "zh"), "默认")
        self.assertEqual(
            tui_settings.shown(desc["model"]["model_options"], {"context": "500k", "fast": "true"}, "en"),
            "context=500k, fast=true",
        )
        self.assertEqual(tui_settings.shown(desc["agent"]["reasoning_effort"], "", "en"), "Follow global default")
        self.assertEqual(tui_settings.shown(desc["agent"]["reasoning_effort"], "", "zh"), "跟随全局默认")

        grok = {
            "id": "m-grok",
            "provider": "acp:cursor",
            "model": "grok-4.7",
            "name": "Grok 4.7",
            "efforts": ["low", "high", "xhigh"],
            "options": [
                {"id": "context", "name": "Context", "default": "256k",
                 "options": [{"value": "256k", "name": "256K"}, {"value": "500k", "name": "500K"}]},
                {"id": "fast", "name": "Fast", "default": "false",
                 "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
            ],
        }
        plain = {"id": "m-plain", "provider": "custom", "model": "plain", "name": "Plain", "efforts": []}

        class _FakeHost:
            def get(self, path):
                if path == "/api/app/models":
                    return {"models": [grok, plain]}
                if path == "/api/app":
                    return {"llm": grok}
                return {}

        host = _FakeHost()
        # _pick_effort for identity scope shows Follow global default (High), Model default, low, high, xhigh
        seen_labels = []

        async def pick_last(_title, labels, **_kw):
            seen_labels.append(list(labels))
            return len(labels) - 1  # xhigh

        id_eff_row = {
            "name": "agent.reasoning_effort",
            "title": "Reasoning effort",
            "about": "",
            "scope": "identity",
            "value": "",
            "description": desc["agent"]["reasoning_effort"],
        }
        with mock.patch.object(tui_settings.views, "choose", side_effect=pick_last):
            chosen = asyncio.run(
                tui_settings._pick_effort(
                    host, Path("."), id_eff_row, own={"agent.model": ""}, values={"model": {"reasoning_effort": "high"}}, lang="en"
                )
            )
        self.assertEqual(chosen, "xhigh")
        self.assertIn("Follow global default (High)", seen_labels[0][0])

        # _pick_effort refuses models with no efforts
        failed_calls = []

        async def rec_fail(title, msg):
            failed_calls.append((title, msg))

        with mock.patch.object(tui_settings.views, "failed", side_effect=rec_fail):
            none_val = asyncio.run(
                tui_settings._pick_effort(
                    host, Path("."), id_eff_row, own={"agent.model": "m-plain"}, values={"model": {}}, lang="en"
                )
            )
        self.assertIsNone(none_val)
        self.assertEqual(len(failed_calls), 1)

        # _edit_model_options picks option 0 (context) -> choice 2 ("500k"), then Done (index 2)
        picks = iter([0, 2, 2])

        async def fake_choose(_title, _labels, **_kw):
            return next(picks)

        opt_row = {
            "name": "agent.model_options",
            "title": "Model options",
            "scope": "identity",
            "value": {},
            "description": desc["agent"]["model_options"],
        }
        with mock.patch.object(tui_settings.views, "choose", side_effect=fake_choose):
            updated = asyncio.run(
                tui_settings._edit_model_options(host, Path("."), opt_row, own={"agent.model": ""}, lang="en")
            )
        self.assertEqual(updated, {"context": "500k"})


if __name__ == "__main__":
    unittest.main()
