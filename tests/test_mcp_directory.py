"""The MCP servers added in one step (host/mcp_directory.py): the chosen ones of
builtin/mcp/directory.toml, and the official MCP Registry's by search."""
import io
import json
import os
from pathlib import Path
import tempfile
import time
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlparse

import helpers  # noqa: F401  (source paths)

from harness.host import connectors, mcp_directory
from harness.problems import Problem
from test_connectors import run
from test_mcp_oauth import Server, browse

ICONS = Path(__file__).resolve().parents[1] / "packages" / "app" / "ui" / "static" / "mcp"


class Base(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.folder.cleanup)


class ChosenTests(Base):
    def test_every_chosen_server_says_how_it_is_reached_and_what_it_asks(self):
        entries = mcp_directory.entries()
        names = [entry["name"] for entry in entries]
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len([entry for entry in entries if entry["featured"]]), 6)
        categories = {key for key, _, _ in mcp_directory.CATEGORIES}
        for entry in entries:
            with self.subTest(entry=entry["name"]):
                self.assertTrue(connectors.NAME.fullmatch(entry["name"]))
                self.assertIn(entry["category"], categories)
                self.assertTrue(entry["title"] and entry["by"] and entry["about"] and entry["about_zh"])
                self.assertEqual(sum(map(bool, (entry["url"], entry["command"], entry["builtin"]))), 1)
                if entry["builtin"]:   # a server of the harness's own: a module of services
                    self.assertTrue((Path(mcp_directory.__file__).parents[1] / "services" / f"{entry['builtin']}.py").is_file())
                elif entry["url"]:
                    self.assertTrue(entry["url"].startswith("https://"))
                    self.assertIn(entry["auth"], ("oauth", "none", "token"))
                    self.assertEqual(entry["auth"] == "token", any(item["to"] == "header" for item in entry["inputs"]))
                else:
                    self.assertIn(entry["command"], mcp_directory.RUNTIMES)
                for item in entry["inputs"]:
                    self.assertIn(item["to"], ("env", "header", "arg"))
                    self.assertTrue(item["name"] and item["label"] and item["label_zh"])
                if entry["icon"]:
                    self.assertTrue((ICONS / entry["icon"]).is_file(), entry["icon"])
                self.assertIsNone(entry["installed"])

    def test_installing_fills_in_what_it_asks_and_it_is_listed_as_installed(self):
        with self.assertRaises(Problem) as refused:
            mcp_directory.install("brave-search")
        self.assertEqual(refused.exception.code, "mcp_value")
        row = mcp_directory.install("brave-search", values={"BRAVE_API_KEY": "k3y"})
        self.assertEqual((row["name"], row["title"], row["command"], row["env"]),
                         ("brave-search", "Brave Search", "npx", ["BRAVE_API_KEY"]))
        self.assertNotIn("sign_in", row)
        row = mcp_directory.install("github", values={"Authorization": "t0ken"})
        row = mcp_directory.install("filesystem", values={"folder": "~/Documents"})
        self.assertEqual(row["args"][-1], str(Path("~/Documents").expanduser()))
        from harness.paths import data
        from harness.services.connectors import configured_servers
        from harness.settings import Credentials, Settings

        servers = configured_servers(Settings(data()).get(), Credentials(data()))
        self.assertEqual(servers["github"]["headers"], {"Authorization": "Bearer t0ken"})
        self.assertEqual(servers["brave-search"]["env"], {"BRAVE_API_KEY": "k3y"})
        installed = {entry["name"]: entry["installed"] for entry in mcp_directory.entries()}
        # filesystem is given a folder: it is added again for another one, so it is never "installed"
        self.assertEqual((installed["brave-search"], installed["github"], installed["filesystem"], installed["linear"]),
                         ("brave-search", "github", None, None))
        self.assertEqual(mcp_directory.install("brave-search", values={"BRAVE_API_KEY": "other"})["name"], "brave-search-2")
        with self.assertRaises(Problem) as refused:
            mcp_directory.install("nothing-of-the-kind")
        self.assertEqual(refused.exception.code, "mcp_directory")

    def test_a_server_that_asks_for_a_sign_in_begins_it_when_installed(self):
        server = Server()
        self.addCleanup(server.close)
        chosen = [{"name": "notes", "title": "Notes", "by": "Notes", "category": "work", "about": "Notes",
                   "about_zh": "笔记", "url": server.url, "auth": "oauth"}]
        with mock.patch.object(mcp_directory, "_chosen", return_value=chosen), \
                mock.patch("webbrowser.open") as opened:
            row = mcp_directory.install("notes", open_browser=True)
            for _ in range(50):
                if opened.called:
                    break
                time.sleep(0.02)
        opened.assert_called_once_with(row["sign_in"])      # one click: the browser opens by itself
        self.assertEqual(row["auth"]["kind"], "oauth")
        self.assertIn("Signed in to notes.", browse(row["sign_in"]))
        self.assertTrue(connectors.mcp_signed_in("notes", timeout=5))
        self.assertEqual(connectors.mcp_test("notes")["tools"][0]["name"], "search_notes")

    def test_gmail_signs_in_in_one_click_and_other_mailboxes_are_added_one_each(self):
        from harness.paths import data
        from harness.services.connectors import configured_servers
        from harness.settings import Credentials, Settings

        unset = {"HARNESS_GOOGLE_CLIENT_ID": "", "HARNESS_GOOGLE_CLIENT_SECRET": ""}
        with mock.patch.dict(os.environ, unset), self.assertRaises(Problem) as refused:
            mcp_directory.install("gmail")
        self.assertEqual(refused.exception.code, "mcp_client")      # says which keys, before anything is added
        self.assertIn("HARNESS_GOOGLE_CLIENT_ID", refused.exception.reason)
        self.assertEqual(connectors.mcp_servers(), [])
        with mock.patch.dict(os.environ, {"HARNESS_GOOGLE_CLIENT_ID": "cid.apps", "HARNESS_GOOGLE_CLIENT_SECRET": "s"}):
            row = mcp_directory.install("gmail")
        self.addCleanup(connectors._SIGNING.clear)
        query = parse_qs(urlparse(row["sign_in"]).query)
        self.assertTrue(row["sign_in"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        self.assertEqual((query["client_id"], query["access_type"], query["scope"]),
                         (["cid.apps"], ["offline"], ["openid email https://mail.google.com/"]))
        self.assertEqual((row["name"], row["builtin"], row["args"]), ("gmail", "mail", ["-m", "harness.services.mail", "gmail"]))
        self.assertEqual(connectors.mcp_servers()[0]["state"], "waiting")   # for the browser
        self.assertEqual(next(e for e in mcp_directory.entries() if e["name"] == "gmail")["installed"], "gmail")
        connectors.mcp_remove("gmail")                              # and the sign-in under way with it
        qq = mcp_directory.install("mail", values={"address": "me@qq.com", "MAIL_PASSWORD": "code"})
        netease = mcp_directory.install("mail", values={"address": "me@163.com", "MAIL_PASSWORD": "code2"})
        self.assertEqual((qq["name"], qq["title"], qq["target"], qq["env"]),
                         ("qq", "Email (IMAP)", "imap me@qq.com", ["MAIL_PASSWORD"]))
        self.assertEqual((netease["name"], netease["target"]), ("163", "imap me@163.com"))
        self.assertIsNone(next(e for e in mcp_directory.entries() if e["name"] == "mail")["installed"])
        servers = configured_servers(Settings(data()).get(), Credentials(data()))
        self.assertEqual((servers["qq"]["args"], servers["qq"]["env"]),
                         (["-m", "harness.services.mail", "imap", "me@qq.com"], {"MAIL_PASSWORD": "code"}))

    def test_the_command_line_browses_and_installs(self):
        status, out, _ = run("mcp", "browse")
        self.assertIn("linear", out)
        self.assertIn("https://mcp.linear.app/mcp · sign-in", out)
        status, out, err = run("mcp", "install", "--value", "BRAVE_API_KEY=k3y", "brave-search")
        self.assertEqual(status, 0, err)
        self.assertIn("Added stdio MCP server brave-search", out)
        with mock.patch.object(mcp_directory, "urlopen", side_effect=OSError("offline")):
            status, out, _ = run("mcp", "browse", "brave")
        self.assertIn("(added as brave-search)", out)


REGISTRY = {"servers": [
    {"server": {"name": "com.example/notes", "title": "Example Notes", "description": "Notes  of\nexample.com",
                "remotes": [{"type": "streamable-http", "url": "https://notes.example.com/mcp",
                             "headers": [{"name": "X-Api-Key", "isRequired": True, "isSecret": True, "description": "API key"}]}]}},
    {"server": {"name": "com.example/old", "remotes": [{"type": "sse", "url": "https://old.example.com/sse"}]}},
    {"server": {"name": "io.github.someone/weather", "description": "Weather",
                "packages": [{"registryType": "npm", "identifier": "@someone/weather-mcp", "version": "1.2.0",
                              "transport": {"type": "stdio"},
                              "environmentVariables": [{"name": "WEATHER_KEY", "isRequired": True, "isSecret": True,
                                                        "description": "Key"}, {"name": "UNITS", "description": "unit"}]}]}},
    {"server": {"name": "io.github.someone/py", "packages": [{"registryType": "pypi", "identifier": "some-mcp",
                                                              "transport": {"type": "stdio"}}]}},
    {"server": {"name": "io.github.someone/needs-args", "packages": [{
        "registryType": "npm", "identifier": "args-mcp", "transport": {"type": "stdio"},
        "packageArguments": [{"type": "positional", "valueHint": "path", "isRequired": True}]}]}},
    {"server": {"name": "app.linear/linear", "remotes": [{"type": "streamable-http", "url": "https://mcp.linear.app/mcp"}]}},
]}


class RegistryTests(Base):
    def answer(self, *args, **kwargs):
        return io.BytesIO(json.dumps(REGISTRY).encode())

    def test_a_search_gives_the_chosen_that_match_then_what_of_the_registry_connects_in_one_step(self):
        mcp_directory._cache.clear()
        with mock.patch.object(mcp_directory, "urlopen", side_effect=self.answer) as asked:
            found = mcp_directory.search("notes linear")
            self.assertEqual(found["chosen"], [])          # no chosen one has both words
            found = mcp_directory.search("linear")
        self.assertIn("search=linear", asked.call_args[0][0].full_url)
        self.assertEqual([entry["name"] for entry in found["chosen"]], ["linear"])
        registry = {entry["name"]: entry for entry in found["registry"]}
        self.assertEqual(sorted(registry), ["notes", "py", "weather"])       # no SSE, no required argument, not linear twice
        self.assertEqual((registry["notes"]["url"], registry["notes"]["inputs"][0]["name"], registry["notes"]["source"]),
                         ("https://notes.example.com/mcp", "X-Api-Key", "registry"))
        self.assertEqual((registry["weather"]["command"], registry["weather"]["args"]), ("npx", ["-y", "@someone/weather-mcp@1.2.0"]))
        self.assertEqual([item["name"] for item in registry["weather"]["inputs"]], ["WEATHER_KEY"])
        self.assertEqual((registry["py"]["command"], registry["py"]["args"]), ("uvx", ["some-mcp"]))
        row = mcp_directory.install(entry=registry["weather"], values={"WEATHER_KEY": "w"})
        self.assertEqual((row["name"], row["target"]), ("weather", "npx -y @someone/weather-mcp@1.2.0"))

    def test_a_registry_that_does_not_answer_still_gives_the_chosen_ones(self):
        mcp_directory._cache.clear()
        with mock.patch.object(mcp_directory, "urlopen", side_effect=OSError("offline")):
            found = mcp_directory.search("notion")
        self.assertEqual([entry["name"] for entry in found["chosen"]], ["notion"])
        self.assertEqual(found["registry"], [])
        self.assertIn("did not answer", found["problem"])
