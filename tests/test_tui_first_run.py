"""The first run in the terminal (tui/first.py): the rows, the steps and the sentences of the app's page, in the language of the settings, and never the words of the host. Nothing of this computer is
asked: what is here, installing, signing in and connecting are stand-ins. The card that comes after it is in test_tui_new_agent.py."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import speaking
from harness import onboarding
from harness.problems import Problem
from harness.settings import Settings
from harness.tui import first

CLAUDE = {"kind": "agent", "provider": "acp:claude-acp", "name": "Claude Code", "account": "Claude", "installed": True, "standalone": True, "signed_in": True, "model": "default"}
ENTRY = {"provider": "acp:claude-acp", "model": "opus", "name": "Opus 5.5", "source": "Claude Code"}


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory, self.asked, self.waited, self.done = Path(folder.name), [], [], []
        self.enterContext(speaking("zh"))

    def model_step(self, agents, picks, *, tryout=None, ways=({"id": "plan", "name": "Claude Subscription"},), sign_in=None):
        """What is kept and what is said, when these rows are taken in turn (None: left)."""
        picks = iter(picks)

        def select(title, rows, **_):
            self.asked.append((title, rows))
            return next(picks)

        def wait(text, function):
            self.waited.append(text)
            return function()

        def signed(provider, method=None):
            if method is None:
                return list(ways)
            self.done.append(("sign in", method))
            if sign_in:
                raise sign_in

        def tried(directory, choice, key=None):
            self.done.append(("connect", choice["provider"]))
            if answer := tryout and tryout.pop(0):
                raise answer

        with mock.patch.multiple(first, select=select, wait=wait), mock.patch.multiple(
                onboarding, found=lambda directory: {"agents": agents, "keys": [], "local": []}, tryout=tried, sign_in=signed, choose=lambda *_: ENTRY, offered=lambda *_: {"models": []},
                named=lambda rows: rows, prepare_agent=lambda provider, log: self.done.append(("install", provider))), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(first, "print_formatted_text", side_effect=lambda text, **_: self.done.append("".join(part for _, part in text))):
            return first.model_step(self.directory)

    def test_the_rows_are_those_of_the_app_and_what_can_be_used_comes_first(self):
        found = {"agents": [CLAUDE | {"signed_in": False}, CLAUDE | {"account": "ChatGPT", "name": "Codex", "signed_in": None}, CLAUDE | {"account": "Grok", "name": "Grok", "installed": False, "signed_in": None}],
                 "keys": [{"name": "OpenAI", "key_env": "OPENAI_API_KEY"}], "local": [{"name": "Ollama", "model": "qwen"}]}
        rows, choices = first.source_rows(found)
        self.assertEqual(rows, ["OpenAI\tAPI Key · OPENAI_API_KEY · 可以用", "qwen\tOllama · 可以用", "ChatGPT\tCodex · 已安装", "Claude\tClaude Code · 未登录", "Grok\t未安装", "API Key", "更多"])
        self.assertEqual(choices[-2:], [first.ADD_KEY, first.MORE])

    def test_one_that_is_not_signed_in_is_signed_in_to_before_it_is_connected_to(self):
        self.assertEqual(self.model_step([CLAUDE | {"signed_in": False}], [0]), ENTRY)
        self.assertEqual(self.done, [("sign in", "plan"), ("connect", "acp:claude-acp"), "✓ Opus 5.5 · Claude Code"])
        self.assertEqual(self.waited, ["正在读取…", "正在打开登录网页…", "在打开的网页里完成登录…", "正在连接 Claude…"])
        self.assertEqual([title for title, _ in self.asked], ["选择模型"])

    def test_one_that_is_not_here_is_installed_and_signed_in_to_when_it_says_so(self):
        out = Problem("Claude Code is not signed in", code="not_signed_in")
        self.model_step([CLAUDE | {"installed": False, "signed_in": None}], [0], tryout=[out, None])
        self.assertEqual(self.done[:-1], [("install", "acp:claude-acp"), ("connect", "acp:claude-acp"), ("sign in", "plan"), ("connect", "acp:claude-acp")])

    def test_one_that_goes_on_saying_that_it_is_not_signed_in_opens_no_page_again(self):
        out = Problem("Claude Code is not signed in", code="not_signed_in")
        self.assertIsNone(self.model_step([CLAUDE], [0, None], tryout=[out, out]))
        self.assertEqual(self.done.count(("sign in", "plan")), 1)
        self.assertEqual(self.done[-2:], ["✗ Claude 还没有登录", "  运行 claude 登录，再试一次"])

    def test_a_failure_is_said_by_its_code_and_never_in_the_words_of_the_host(self):
        for agent, error, said in ((CLAUDE, Problem("no connection to Claude Code", code="network"), ["✗ 连不上 Claude", "  检查网络，再试一次"]),
                                   (CLAUDE, RuntimeError("ACP request failed (-32000) at C:/x/y.js"), ["✗ Claude 没有回应", "  再试一次，或换一个"]),
                                   (CLAUDE | {"provider": "acp:antigravity", "name": "Antigravity CLI", "account": "Gemini"}, Problem("not here", code="agent_missing"), ["✗ 还没有安装 Gemini"])):
            with self.subTest(error):
                self.done = []
                self.assertIsNone(self.model_step([agent], [0, None], tryout=[error]))
                self.assertEqual(self.done[1:][:len(said)], said)
        self.done = []
        self.model_step([CLAUDE | {"signed_in": False}], [0, None], sign_in=Problem("ended at C:/x", code="sign_in_failed"))
        self.assertEqual(self.done[1:], ["✗ 没有登录上 Claude", "  再登录一次，在打开的网页里完成"])

    def test_the_whole_of_it_is_in_the_language_of_the_settings(self):
        for language, over in (("zh", "未更改"), ("en", "Nothing changed")):
            with self.subTest(language), speaking("en" if language == "zh" else "zh"):
                Settings(self.directory).update({"general": {"language": language}})
                said = []
                with mock.patch.object(first, "model_step", return_value=None), mock.patch.object(first, "say", side_effect=lambda *parts: said.append("".join(part if isinstance(part, str) else part[1] for part in parts))):
                    self.assertFalse(first.run(self.directory, version="1.0"))
                self.assertEqual(said, ["The Harness 1.0", "", over])
                with mock.patch.multiple(first, model_step=mock.DEFAULT, agent_step=mock.Mock(return_value=True), background_step=mock.DEFAULT, say=mock.DEFAULT) as steps:
                    self.assertTrue(first.run(self.directory, version="1.0"))
                self.assertEqual([call.args[0][1] for call in steps["say"].call_args_list if isinstance(call.args[0], tuple)][1:], onboarding.next_steps())


if __name__ == "__main__":
    unittest.main()
