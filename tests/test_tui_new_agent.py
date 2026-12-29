"""The form for a new agent in the terminal, with the fields that the host really has, given to its real route: nothing between the two is made up here. What the other frontends make is in
test_agent_creation.py; this one is where the libraries of the terminal are installed."""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

from test_agent_creation import Alone, Host  # first: it finds the packages

from helpers import speaking
from harness.tui import new_agent, views
from harness_agent import host


def chosen(where, language="zh"):
    """What is made in the form at the host `where`, which is in this language."""
    with mock.patch.object(new_agent, "language", mock.AsyncMock(return_value=language)), speaking(language):
        return asyncio.run(new_agent.new_agent(where))


class FormTests(Alone):
    def test_what_cannot_be_is_said_at_the_prompt_and_the_card_is_that_of_the_app(self):
        host.identity_change(None, {"action": "new", "name": "小薇"})
        shown, said = [], []

        async def browse(title, rows, **given):
            shown.append((title, rows))
            return ("enter", 0) if len(shown) == 1 else None

        async def ask(label, *_, check, **__):
            said.extend([await check("小薇"), await check("小赛")])

        with mock.patch.object(views, "browse", browse), mock.patch.object(views, "ask", ask):
            self.assertIsNone(chosen(Host(None)))
        self.assertEqual(said, ["已经有一个伙伴叫“小薇”，换一个名字", ""])
        self.assertEqual((shown[0][0], [row.split("  ")[0] for row in shown[0][1]]), ("新建伙伴", ["名字", "形象", "模型", "人设", "帮我写…", "工作区", "更多", "创建"]))

    def test_an_agent_of_another_product_that_is_found_here_is_brought_over(self):
        asked, elsewhere = [], Host(None)
        elsewhere.get = lambda path: {"found": [{"kind": "openclaw", "folder": "there"}]} if path == "/api/app/elsewhere" else Host.get(elsewhere, path)
        elsewhere.post = lambda path, body, *_: asked.append((path, body)) or {"identity": "clawd", "name": "Clawd"}

        async def browse(title, rows, **_):
            return "enter", rows.index("导入本机的 OpenClaw")

        with mock.patch.object(views, "browse", browse):
            self.assertEqual(chosen(elsewhere), {"id": "clawd", "name": "Clawd"})
        self.assertEqual(asked, [("/api/agent/take", {"action": "import", "kind": "openclaw"})])

    def test_a_refusal_is_said_over_the_card_which_keeps_what_was_chosen(self):
        steps, tops = iter(["Name", "More", "Own folder", "Create", None]), []
        folder = self.root / "full"
        folder.mkdir()
        (folder / "mine.txt").write_text("mine", encoding="utf-8")

        async def browse(title, rows, *, top="", **_):
            tops.append("".join(part for _, part in top))
            wanted = next(steps)
            return wanted and ("enter", next(at for at, one in enumerate(rows) if one.startswith(wanted)))

        with mock.patch.object(views, "browse", browse), mock.patch.object(views, "ask", mock.AsyncMock(side_effect=["Nova", str(folder)])), mock.patch.object(views, "confirm", mock.AsyncMock(return_value=True)) as confirm:
            self.assertIsNone(chosen(Host(None), "en"))
        self.assertEqual(tops, ["", "", "", "", "✗ This folder cannot be its own folder. Choose an empty one"])
        self.assertEqual(confirm.await_args.args, ("Discard what you entered?",))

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
            made = chosen(Host(None), "en")
        self.assertEqual(made, {"id": "nova", "name": "Nova"})
        found = self.made()
        self.assertEqual((found["name"], found["limit"], found["preset"]), ("Nova", 7.0, "ghost-mint"))


if __name__ == "__main__":
    unittest.main()
