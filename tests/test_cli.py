"""The command line's own flags."""

import contextlib
import io
import unittest
from unittest.mock import patch

import helpers  # noqa: F401  (the repository on sys.path)

from types import SimpleNamespace

from harness import __version__  # noqa: E402
from harness.cli import _identity, _the_chat, main  # noqa: E402


class VersionTest(unittest.TestCase):
    def test_version_prints_the_core_version_and_exits_cleanly(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            main(["--version"])
        self.assertEqual(stop.exception.code, 0)
        self.assertEqual(out.getvalue(), f"the-harness {__version__}\n")


class ChatIdentityTest(unittest.TestCase):
    def test_external_agents_alone_provides_no_chat_identity(self):
        from harness_external_agents import host

        with patch("harness.extensions.modules", return_value=[host]):
            self.assertIsNone(_identity(SimpleNamespace()))


class _Host:
    def get(self, path):
        return {"chats": [{"chat": "main", "title": "Main conversation", "updated": 1},
                          {"chat": "c-1", "title": "Echo · Lin", "updated": 5}]}


class ConversationTest(unittest.TestCase):
    def test_continue_goes_on_with_the_main_conversation(self):
        self.assertIsNone(_the_chat(_Host(), "default", SimpleNamespace(continue_last=True, session=None), ask=False))

    def test_a_conversation_is_named_by_its_id_or_title(self):
        for name in ("c-1", "Echo · Lin", "lin"):
            self.assertEqual(_the_chat(_Host(), "default", SimpleNamespace(continue_last=False, session=name), ask=False), "c-1")


class CommandTest(unittest.TestCase):
    def said(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(list(words)), 0)
        return out.getvalue()

    def test_what_an_identity_no_longer_has_is_not_offered(self):
        from harness.cli import AGENT_LIBRARY, FIRST_USE

        self.assertNotIn("skills", FIRST_USE)
        self.assertEqual(AGENT_LIBRARY, ("tree", "memory"))
        sessions = self.said("sessions", "--help")
        for gone in ("new [TITLE]", "rename", "archive", "unpin", "delete CHAT"):
            self.assertNotIn(gone, sessions)
        completion = self.said("completion", "bash")
        for line in completion.splitlines():
            if line.strip().startswith(("agent)", "ghost)", "library)", "sessions)")):
                for gone in ("queue", "compact", "skills", "undo", "rename CHAT", "archive", "pin"):
                    self.assertNotIn(gone, line)


if __name__ == "__main__":
    unittest.main()


class ConfigTest(unittest.TestCase):
    """the-harness config over a data folder of its own; every key here is a made-up string."""

    KEY = "OPENROUTER_API_KEY"

    def setUp(self):
        import os
        import tempfile

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {"HARNESS_DATA": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(self.KEY, None)
        self.folder = folder.name

    def config(self, *words):
        from harness.cli import _config

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = _config(list(words))
        return status, out.getvalue()

    def kept(self):
        from harness.settings import Credentials

        return Credentials(self.folder, [self.KEY]).secret(self.KEY)

    def test_a_provider_key_is_not_written_or_removed_for_an_identity(self):
        from harness.problems import Problem

        self.config("set", self.KEY, "fake-first-value-1111")
        for words in (("set", self.KEY, "fake-second-value-2222", "--identity", "no-such-id"),
                      ("set", self.KEY, "fake-second-value-2222", "--identity", "work", "--json"),
                      ("unset", self.KEY, "--identity", "work")):
            with self.assertRaises(Problem) as refused:
                self.config(*words)
            self.assertEqual(refused.exception.code, "global_setting")
            self.assertIn("without --identity", refused.exception.fix)
            self.assertNotIn("fake-", str(refused.exception))
            self.assertEqual(self.kept(), "fake-first-value-1111")
        self.assertEqual(self.config("unset", self.KEY), (0, f"{self.KEY} is no longer kept\n"))
        self.assertIsNone(self.kept())

    def test_setting_and_unsetting_a_provider_key_answer_in_json(self):
        import json

        status, text = self.config("set", self.KEY, "fake-first-value-1111", "--json")
        self.assertEqual((status, json.loads(text)), (0, {"key": self.KEY, "set": True}))
        self.assertEqual(self.kept(), "fake-first-value-1111")
        status, text = self.config("unset", self.KEY, "--json")
        self.assertEqual((status, json.loads(text)), (0, {"key": self.KEY, "set": False}))
        self.assertIsNone(self.kept())
        # Without --json the sentences are as before.
        status, text = self.config("set", self.KEY, "fake-first-value-1111")
        self.assertEqual((status, text.startswith(f"{self.KEY} is kept with the credentials (")), (0, True))
        self.assertNotIn("fake-", text)

    def test_a_section_of_hidden_settings_says_how_to_show_them(self):
        from harness.problems import Problem

        with self.assertRaises(Problem) as hidden:
            self.config("show", "access")
        self.assertEqual(hidden.exception.code, "hidden_setting")
        self.assertEqual(hidden.exception.fix, "the-harness config show access --all")
        status, text = self.config("show", "access", "--all")
        self.assertEqual(status, 0)
        self.assertIn("access.capabilities", text)
        # A name that is no section is still said to be none.
        with self.assertRaises(Problem) as unknown:
            self.config("show", "no-such-section")
        self.assertEqual((unknown.exception.code, unknown.exception.reason),
                         ("no_setting", "no settings section no-such-section"))

    def test_a_saved_value_equal_to_the_default_is_not_marked_changed(self):
        import json

        def theme():
            rows = json.loads(self.config("show", "general", "--json")[1])
            return next(row for row in rows if row["setting"] == "general.theme")

        self.assertEqual((theme()["value"], theme()["changed"]), ("system", False))
        self.config("set", "general.theme", "system")
        self.assertEqual((theme()["value"], theme()["changed"]), ("system", False))
        self.assertNotIn("* general.theme", self.config("show", "general")[1])
        self.config("set", "general.theme", "dark")
        self.assertEqual((theme()["value"], theme()["changed"]), ("dark", True))
        self.assertIn("* general.theme", self.config("show", "general")[1])

    def test_an_empty_identity_is_refused_before_anything_is_read_or_written(self):
        import json

        from harness.problems import Problem

        self.config("set", self.KEY, "fake-first-value-1111")
        for words in (("unset", self.KEY), ("set", self.KEY, "fake-second-value-2222"),
                      ("set", "general.theme", "dark"), ("unset", "general.theme"),
                      ("get", "general.theme"), ("show", "general")):
            for blank in ("", "  "):
                with self.assertRaises(Problem) as refused:
                    self.config(*words, "--identity", blank, "--json")
                self.assertEqual(refused.exception.code, "no_identity")
                self.assertNotIn("fake-", str(refused.exception))
        self.assertEqual(self.kept(), "fake-first-value-1111")
        self.assertEqual(json.loads(self.config("get", "general.theme", "--json")[1])["value"], "system")

    def test_an_empty_provider_key_is_refused_and_the_kept_one_stays(self):
        from harness.problems import Problem

        for kept in (None, "fake-first-value-1111"):
            if kept:
                self.config("set", self.KEY, kept)
            for empty in ("", "   "):
                with self.assertRaises(Problem) as refused:
                    self.config("set", self.KEY, empty, "--json")
                self.assertEqual(refused.exception.code, "setting_value")
                self.assertEqual(refused.exception.fix, f"the-harness config unset {self.KEY}")
                self.assertEqual(self.kept(), kept)

    def test_a_setting_named_by_its_sections_other_name_reads_the_identitys_value(self):
        import json

        class Host:
            def __init__(self):
                self.own, self.sent = {}, []

            def get(self, path):
                return {"values": {"agent.wakes_at_once": 4, **self.own}, "own": self.own}

            def post(self, path, body):
                self.sent.append(body)
                self.own = {"agent.wakes_at_once": body["value"]}
                return self.get(path)

        host = Host()
        with patch("harness.host.Host.connect", return_value=host):
            # ghost is another name of the section agent: the host answers by the one name it has.
            status, text = self.config("set", "ghost.wakes_at_once", "12", "--identity", "work", "--json")
            self.assertEqual((status, json.loads(text)["value"]), (0, 12))
            self.assertEqual(self.config("set", "ghost.wakes_at_once", "12", "--identity", "work")[1],
                             "ghost.wakes_at_once = 12 for work\n")
            for name in ("ghost.wakes_at_once", "agent.wakes_at_once"):
                self.assertEqual(self.config("get", name, "--identity", "work")[1], "12\n")

    def test_a_switch_of_a_map_is_set_as_the_refusal_writes_it(self):
        from harness.problems import Problem

        # name=false is what the refusal of anything else shows; JSON says the same.
        for typed in ("web_search=false", "web_search = false", "web_search=False", '{"web_search": false}'):
            self.config("unset", "access.capabilities")
            status, text = self.config("set", "access.capabilities", typed)
            self.assertEqual((status, text), (0, 'access.capabilities = {"web_search": false, "browser": true}\n'), typed)
        self.assertIn('"browser": true', self.config("set", "access.capabilities", "web_search=true,browser=TRUE")[1])
        for typed in ("web_search=maybe", "web_search=0", '{"web_search": "maybe"}', '{"web_search": 1}'):
            with self.assertRaises(Problem) as refused:
                self.config("set", "access.capabilities", typed)
            self.assertEqual(refused.exception.code, "setting_value", typed)
            self.assertIn("true or false", str(refused.exception))

    def test_a_number_too_large_for_a_float_is_refused_as_out_of_range(self):
        from harness import settings
        from harness.problems import Problem

        huge = 10 ** 310
        for typed in (str(huge), str(-huge)):
            with self.assertRaises(Problem) as refused:
                self.config("set", "limits.max_steps", typed, "--json")
            self.assertEqual((refused.exception.code, refused.exception.reason),
                             ("setting_value", "limits.max_steps is between 0 and 10000"))
        # The same refusal whatever gives the value: a number, or its digits.
        for value in (huge, str(huge), -huge, float("inf"), 10001):
            with self.assertRaisesRegex(ValueError, "limits.max_steps is between 0 and 10000"):
                settings.check("limits", "max_steps", value)
        with self.assertRaisesRegex(ValueError, "is a whole number"):
            settings.check("limits", "max_steps", 2.5)
        with self.assertRaisesRegex(ValueError, "is a number"):
            settings.check("limits", "max_steps", float("nan"))
        self.assertEqual((settings.check("limits", "max_steps", "25"), settings.check("limits", "max_steps", 25.0)), (25, 25))
    def test_show_for_an_identity_reads_past_what_is_no_section(self):
        """the-harness mcp add leaves a list at the top of the file (connectors), also when
        the server is removed again: it has no settings to compare."""
        import json
        from pathlib import Path

        Path(self.folder, "config.toml").write_text('connectors = []\n\n[agent]\nreasoning_effort = "high"\n',
                                                    encoding="utf-8")

        class Host:
            def get(self, path):
                return {"values": {"agent.reasoning_effort": "high"}, "own": {}}

        with patch("harness.host.Host.connect", return_value=Host()):
            status, out = self.config("show", "agent", "--identity", "work", "--all", "--json")
            text = self.config("show", "--identity", "work")[1]
        row = next(row for row in json.loads(out) if row["setting"] == "agent.reasoning_effort")
        self.assertEqual((status, row["value"], row["changed"]), (0, "high", False))
        self.assertIn("agent.reasoning_effort", text)

    def test_an_identity_value_equal_to_the_one_it_would_have_is_not_marked_changed(self):
        import json

        default = {"web_search": True, "browser": True}

        class Host:
            own = {}

            def get(self, path):
                return {"values": {"access.capabilities": default, **self.own}, "own": self.own}

        host = Host()

        def row(*more):
            with patch("harness.host.Host.connect", return_value=host):
                rows = json.loads(self.config("show", "access", "--identity", "work", "--all", "--json", *more)[1])
            return next(row for row in rows if row["setting"] == "access.capabilities")

        self.assertEqual((row()["value"], row()["changed"]), (default, False))
        # Its own value, the same as the one it would have without it (the keys in another order).
        host.own = {"access.capabilities": {"browser": True, "web_search": True}}
        self.assertEqual((row()["value"], row()["changed"]), (default, False))
        host.own = {"access.capabilities": {"browser": False, "web_search": True}}
        self.assertEqual(row()["changed"], True)
