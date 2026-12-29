"""The form for a new agent in the terminal, with the fields that the host really has, given to its real route: nothing between the two is made up here. What the other frontends make is in
test_agent_creation.py; this one is where the libraries of the terminal are installed."""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from test_agent_creation import Alone, Host  # first: it finds the packages

from harness.tui import views
from harness.tui.new_agent import new_agent
from harness_agent import host


class FormTests(Alone):
    def test_it_makes_the_same_agent_as_the_others(self):
        rows = [one["label"]["en"] for one in host.presets(None, {})["fields"]]
        steps = iter(["More", *(row for row in rows if row in ("Name", "Look", "24-hour limit (US$)", "ID")), "Create"])
        typed = iter(["Nova", "nova", "7"])

        async def browse(title, shown, **_):
            wanted = next(steps)
            return "enter", next(at for at, one in enumerate(shown) if one.startswith(wanted))

        async def ask(*_, **__):
            return next(typed)

        async def choose(title, shown, **_):
            return shown.index("Mint")

        with mock.patch.object(views, "browse", browse), mock.patch.object(views, "choose", choose), mock.patch.object(views, "ask", ask), mock.patch.object(views, "failed", side_effect=AssertionError):
            made = asyncio.run(new_agent(Host(None), "en"))
        self.assertEqual(made, {"id": "nova", "name": "Nova"})
        found = self.made()
        self.assertEqual((found["name"], found["limit"], found["preset"]), ("Nova", 7.0, "ghost-mint"))


if __name__ == "__main__":
    unittest.main()
