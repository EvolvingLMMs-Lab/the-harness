"""The full-screen views of the terminal chat on what the host's routes answer: the calendar by
day, week and month with who did what; the usage with plan calls as calls and an empty
stretch said; the connectors in three classes, a channel drawn from its package's declaration
alone; the behavior tree and the memory; the settings by their titles, pages and choice names; what
deleting an identity takes with it. No channel is named anywhere in the terminal's code."""
import asyncio
from pathlib import Path
import re
import time
import unittest
from unittest import mock

import helpers  # noqa: F401

from harness import spending
from harness.core import format as formats
from harness.tui import agent as life_view, calendar, connectors, settings as tui_settings, usage, views, world
from harness.texts import t
from harness.words import word


class Client:
    """An identity's routes answered from a table; what was posted is kept."""

    identity = "work"

    def __init__(self, answers=None):
        self.answers, self.posted, self.asked = answers or {}, [], []

    def get(self, name, **query):
        self.asked.append(query)
        found = self.answers[name]
        return found(query) if callable(found) else found

    def post(self, name, body=None):
        self.posted.append((name, body))
        found = self.answers.get("post:" + name, {})
        return found(body) if callable(found) else found


def answered(*answers):
    """views.choose / ask / confirm that give these answers in turn (None once they run out)."""
    left = list(answers)

    async def answer(*args, **options):
        return left.pop(0) if left else None

    return answer


class CalendarTests(unittest.TestCase):
    NOW = time.mktime((2026, 11, 26, 12, 0, 0, 0, 0, -1))   # a Thursday

    def at(self, day, hour, minute=0):
        return time.mktime((2026, 11, day, hour, minute, 0, 0, 0, -1))

    def test_the_stretches_of_a_day_a_week_and_a_month(self):
        day = calendar.span("day", self.NOW)
        self.assertEqual((time.localtime(day[0])[:4], round((day[1] - day[0]) / 3600)), ((2026, 11, 26, 0), 24))
        week = calendar.span("week", self.NOW)
        self.assertEqual((time.localtime(week[0])[:3], time.localtime(week[1])[:3]), ((2026, 11, 23), (2026, 11, 30)))
        month = calendar.span("month", self.NOW)
        self.assertEqual((time.localtime(month[0])[:3], time.localtime(month[1])[:3]), ((2026, 11, 1), (2026, 12, 1)))
        self.assertEqual(time.localtime(calendar.span("month", calendar.moved("month", self.NOW, 1))[0])[:3], (2026, 12, 1))
        self.assertEqual(time.localtime(calendar.span("week", calendar.moved("week", self.NOW, -1))[0])[:3], (2026, 11, 16))

    def entries(self):
        return [{"id": "log-1", "title": "git push origin main", "start": self.at(26, 9), "end": self.at(26, 9, 5),
                 "kind": "task", "who": "own", "outcome": "refused", "refused": True},
                {"id": "log-2", "title": "battery low", "start": self.at(26, 10), "end": self.at(26, 10), "kind": "reaction",
                 "who": "tree", "outcome": "done", "note": "paused the download"},
                {"id": "log-2b", "title": "autonomous paused", "start": self.at(26, 11), "end": self.at(26, 12),
                 "kind": "paused", "who": "owner"},
                {"id": "log-3", "title": "asleep", "start": self.at(26, 13), "end": self.at(26, 15), "kind": "asleep"},
                {"id": "c1", "title": "weekly report", "start": self.at(27, 9), "end": self.at(27, 9, 30), "kind": "goal",
                 "planned": True, "by": "owner", "has_end": True, "repeat": "weekly"}]

    def test_a_week_has_each_days_name_over_who_did_what_and_how_it_ended(self):
        start, end = calendar.span("week", self.NOW)
        rows, headers, items = calendar.rows(self.entries(), "week", start, end, now=self.NOW)
        self.assertEqual([rows[index] for index in headers], ["Thu 11-26 · today", "Fri 11-27"])
        text = "\n".join(rows)
        self.assertRegex(text, r"09:00 +⊘ +git push origin main +Autonomous run · refused by the safety layer")
        self.assertNotIn("battery low", text)
        self.assertRegex(text, r"11:00–12:00 +⏸ +Paused +until 12:00")
        self.assertRegex(text, r"13:00–15:00 +☾ +Asleep +until 15:00")
        self.assertRegex(text, r"09:00–09:30 +· +weekly report +Created by you · Goal · Every week")
        self.assertEqual(items[-1]["id"], "c1")

    def test_a_month_has_a_row_for_every_day(self):
        start, end = calendar.span("month", self.NOW)
        rows, headers, items = calendar.rows(self.entries(), "month", start, end, now=self.NOW)
        self.assertEqual((len(rows), headers), (30, []))
        self.assertRegex(rows[25], r"Thu 11-26 · today +1 refused · Paused · Asleep")
        self.assertRegex(rows[26], r"Fri 11-27 +1 planned +weekly report")
        self.assertEqual(items[26][0], "day")

    def test_an_entry_put_in_the_past_is_missed_not_done_refused_or_failed(self):
        missed = {"id": "c9", "title": "call the bank", "start": self.at(25, 9), "end": self.at(25, 9, 30), "kind": "task",
                  "planned": True, "by": "owner", "missed": True, "outcome": "missed"}
        self.assertRegex(calendar.entry_row(missed), r"09:00 +◌ +call the bank +Created by you · missed$")
        start, end = calendar.span("month", self.NOW)
        rows, _, _ = calendar.rows([missed, *self.entries()], "month", start, end, now=self.NOW)
        self.assertRegex(rows[24], r"Wed 11-25 +1 missed")
        self.assertNotIn("planned", rows[24])
        self.assertRegex(calendar.details(missed), r"Outcome +missed")

    def test_live_running_turn_renders_as_in_progress_until_now(self):
        running = {"id": "live-j1", "title": "folder.changed in sihan-machine", "start": self.at(26, 11, 30),
                   "end": self.at(26, 12, 0), "has_end": True, "kind": "turn", "by": "agent", "who": "own",
                   "outcome": "pending", "live": True, "place": "sihan-machine"}
        self.assertRegex(calendar.entry_row(running), r"11:30–now +● +folder\.changed in sihan-machine +Autonomous run · in progress")
        start, end = calendar.span("month", self.NOW)
        rows, _, _ = calendar.rows([running, *self.entries()], "month", start, end, now=self.NOW)
        self.assertRegex(rows[25], r"Thu 11-26 · today +1 in progress · 1 refused · Paused")
        detail = calendar.details(running)
        self.assertIn("– now", detail)
        self.assertIn("in progress", detail)

    def test_an_empty_stretch_has_no_rows(self):
        self.assertEqual(calendar.rows([], "week", *calendar.span("week", self.NOW)), ([], [], []))


class CalendarViewTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_edit_remove_and_undo_go_through_the_calendar_route(self):
        now = time.time()
        entry = {"id": "c1", "title": "weekly report", "start": now + 600, "end": now + 2400, "kind": "task", "planned": True,
                 "by": "owner", "has_end": True}
        client = Client({"calendar": {"entries": [entry], "paused": False}, "usage": {"today": {}},
                         "post:calendar": lambda body: {"result": {"id": "c2"}} if body["action"] == "add" else {"result": {}}})
        notes = []
        keys = iter([("c", 1), ("e", 1), ("x", 1), ("z", 1), ("/", 1), None, None])

        async def browse(title, rows, **options):
            return next(keys)

        with mock.patch.object(views, "browse", side_effect=browse), \
                mock.patch.object(views, "ask", side_effect=answered("standup", "09:30", "new title", "report")), \
                mock.patch.object(views, "choose", side_effect=answered(1, 0)):
            await calendar.calendar_view(client, notes.append)
        bodies = [body for _, body in client.posted]
        self.assertEqual(bodies[0], {"action": "add", "title": "standup", "at": "09:30", "kind": "goal"})
        self.assertEqual(bodies[1], {"action": "update", "id": "c1", "title": "new title"})
        self.assertEqual(bodies[2], {"action": "remove", "id": "c1"})
        self.assertEqual(bodies[3], {"action": "restore", "id": "c1"})   # z puts back what was removed last
        self.assertTrue(any("weekly report" in note and "/calendar" in note for note in notes))
        self.assertIn({"q": "report"}, client.asked)   # / asks the host for the entries with the text

    async def test_removing_an_entry_that_repeats_asks_once_and_names_the_whole_series(self):
        now = time.time()
        entry = {"id": "c1", "title": "weekly report", "start": now + 600, "end": now + 2400, "kind": "task", "planned": True, "by": "owner", "has_end": True, "repeat": "weekly"}
        client = Client({"calendar": {"entries": [entry], "paused": False}, "usage": {"today": {}}})
        questions, answers = [], iter([False, True])

        async def confirm(title, text="", yes="Yes", no="No", **options):
            questions.append((title, text, yes, no))
            return next(answers)

        with mock.patch.object(views, "browse", side_effect=answered(("x", 1), ("x", 1))), mock.patch.object(views, "confirm", side_effect=confirm):
            await calendar.calendar_view(client, lambda text: None)
        self.assertEqual(questions, [("Delete all occurrences of “weekly report”?", "It cannot be deleted for one occurrence only.", "Delete all", "Cancel")] * 2)
        self.assertEqual([body for _, body in client.posted], [{"action": "remove", "id": "c1"}])   # the first answer was no


class UsageTests(unittest.TestCase):
    TODAY = {"date": "2026-11-26", "cost_usd": 0.5, "own_usd": 0.1, "unpriced_calls": 3}
    QUOTA = {"limit": 2.0, "left": 0, "next": 1798174800.0}

    def test_a_stretch_without_a_call_says_so(self):
        text = "\n".join(usage.rows({"today": self.TODAY, "quota": self.QUOTA, "days": [], "start": "2026-11-20", "end": "2026-11-26"}, "Last 7 days"))
        self.assertRegex(text, r"24-hour limit +\$2\nAvailable now +0% · \d\d:\d\d\nToday \$0\.50 · on its own \$0\.10")
        self.assertIn("Empty", text)
        self.assertNotIn("By day", text)

    def test_a_way_to_split_it_in_which_nothing_is_told_apart_is_not_shown(self):
        """As in the app (usage_page.test.mjs): the first that says something is shown instead, and no key leads to the others."""
        answer = {"today": self.TODAY, "quota": self.QUOTA, "days": [{"date": "2026-11-26", "calls": 5, "cost_usd": 0.5}], "start": "2026-11-26", "end": "2026-11-26",
                  "calls": {"total": 5, "priced": 5}, "cost_usd": 0.5, "by_chat": [], "by_task": [{"kind": "other", "id": "", "calls": 5, "cost_usd": 0.5}],
                  "by_model": [{"model": "a-model", "basis": "reported", "calls": 5, "cost_usd": 0.5}]}
        for tab in ("by_chat", "by_task", "all"):
            text = "\n".join(usage.rows(answer, "Today", tab=tab))
            self.assertIn("By model (1)", text)
            self.assertNotRegex(text, "By chat|By task|Other")
        offered = []

        async def browse(title, rows, *, keys, **_):
            offered.append("".join(keys))

        def keys():
            with mock.patch.object(views, "browse", browse):
                asyncio.run(usage.usage_view(mock.Mock(host=None, identity="ada", get=lambda *_, **__: answer), None))
            return offered[-1]

        self.assertEqual(keys(), "twmoilfea")
        answer["by_chat"] = [{"chat": "main", "there": True, "calls": 2, "cost_usd": 0.1}]
        self.assertEqual(keys(), "twmcoilfeda")
        self.assertRegex("\n".join(usage.rows(answer, "Today", tab="by_chat")), r"By chat \(2\)\n  Main conversation .*\n  Other ")

    def test_the_numbers_of_the_route_by_day_chat_task_and_model(self):
        answer = {"today": self.TODAY, "start": "2026-11-20", "end": "2026-11-26", "cost_usd": 0.03, "plan_usd": 0.4,
                  "seconds": 12.5, "calls": {"total": 4, "priced": 2, "plan": 1, "unpriced": 1},
                  "days": [{"date": "2026-11-25", "cost_usd": 0.01, "calls": 1}, {"date": "2026-11-26", "cost_usd": 0.02, "calls": 3}],
                  "by_chat": [{"chat": "main", "title": "Main conversation", "there": True, "cost_usd": 0.02, "calls": 2},
                              {"chat": "gone", "title": "Old chat", "there": False, "cost_usd": 0.0, "calls": 1}],
                  "by_task": [{"kind": "learning", "id": "review", "title": "", "cost_usd": 0.01, "calls": 1}],
                  "by_model": [{"model": "a-model", "basis": "reported", "cost_usd": 0.03, "calls": 2},
                               {"model": "an agent's plan", "basis": "plan", "cost_usd": 0, "plan_usd": 0.4, "calls": 1}]}
        text = "\n".join(usage.rows(answer, "Last 7 days"))
        self.assertIn("$0.03 · 4 calls (2 priced · 1 on the plan · 1 free or local)", text)
        self.assertIn("plan list price: $0.40", text)   # a call, never invented dollars
        self.assertRegex(text, r"2026-11-26 +█+ +\$0\.02 +3 calls")
        # Every way to split it adds up to the 4 calls: what is in no conversation, or for nothing that has a name, is "Other".
        self.assertRegex(text, r"By chat \(3\)[\s\S]*\n  Other +\S+ +\$0\.01 +1 call\b[\s\S]*By task \(2\)[\s\S]*\n  Other +\S+ +\$0\.02 +3 calls")
        self.assertRegex(text, r"Old chat \(deleted\)")
        self.assertRegex(text, r"Learning · review")
        self.assertRegex(text, r"an agent's plan +plan +1 call")


CHANNELS = {"identity": "default", "from": {"en": "Channels come from channel packages: harness install NAME."},
            "kinds": [{"kind": "example", "package": "example-chat", "name": {"en": "Example Chat"}, "about": {"en": "a test"},
                       "fields": [{"id": "dm", "kind": "choice", "label": {"en": "Strangers' private messages"},
                                   "default": "pairing", "choices": [{"value": "pairing", "en": "Ask me first"},
                                                                     {"value": "open", "en": "Anyone"}]},
                                  {"id": "server", "kind": "text", "label": {"en": "Server address"}, "required": True},
                                  {"id": "quiet", "kind": "bool", "label": {"en": "Quiet at night"}, "default": False},
                                  {"id": "token", "kind": "secret", "label": {"en": "Token"}}],
                       "groups": None}],
            "mcp": [{"kind": "mcp-notes", "name": "Notes", "fields": [{"id": "KEY", "kind": "secret", "label": "Key", "required": False}]}],
            "channels": [{"account": "example-1", "kind": "example", "title": "My account", "state": "not connected", "reason": "the login is refused", "online": False,
                          "values": {"dm": "pairing"}, "asks": ["server", "token"], "speaks": True, "admission": {"people": "ask first", "groups": "everyone", "each": False}, "people": [], "groups": [],
                          "asking": [{"request": "request-1", "name": "Sam", "group": None, "said": 2, "words": [{"name": "Sam", "text": "hello?"}], "time": 0}]}]}


DIRECTORY = {"categories": [{"id": "work", "en": "Work", "zh": "工作"}], "chosen": [
    {"name": "linear", "title": "Linear", "about": "Issues", "url": "https://mcp.linear.app/mcp", "auth": "oauth",
     "inputs": [], "installed": None, "source": "chosen"},
    {"name": "brave-search", "title": "Brave Search", "about": "Search", "command": "npx", "auth": None,
     "inputs": [{"name": "BRAVE_API_KEY", "to": "env", "secret": True, "label": "API key", "get": "https://brave.com"}],
     "installed": None, "source": "chosen"}], "registry": [], "problem": ""}


class Host:
    """The host's /api/app/mcp and /api/app/mcp_directory as the terminal asks them."""

    def __init__(self):
        self.posted, self.parsed, self.signed_in_after, self.asked, self.registry = [], [], 0, 0, []

    def get(self, path, timeout=None):
        if path.startswith("/api/app/mcp_directory"):
            return {**DIRECTORY, "registry": self.registry if "q=" in path else []}
        self.asked += 1
        return {"servers": [{"name": "linear", "auth": {"signed_in": self.asked > self.signed_in_after, "error": ""}}]}

    def post(self, path, body, timeout=None):
        self.posted.append((path, body))
        action, name = body["action"], body.get("name") or "example"
        if action == "parse":
            return {"result": self.parsed}
        if action == "install":
            return {"result": {"name": name, "title": name, **({"sign_in": "https://auth.example/s"} if name == "linear" else {})}}
        if action == "add":
            return {"result": {"name": name, "title": body.get("title") or name, "auth": None}}
        if action == "test":
            return {"result": {"tools": [{"name": "a"}, {"name": "b"}]}}
        return {"result": {}}


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    def test_the_three_classes_each_with_its_rows_and_a_way_to_add(self):
        rows, headers, items = connectors.listing({
            "channels": CHANNELS, "mcp": {"servers": [{"name": "files", "transport": "stdio", "target": "node server.js",
                                                       "enabled": True, "state": "ready", "tools_on": 2, "tools_all": 3},
                                                      {"name": "linear", "title": "Linear", "transport": "http",
                                                       "target": "https://mcp.linear.app/mcp", "enabled": True,
                                                       "state": "sign_in"}]},
            "acp": {"agents": [{"id": "acp:one", "name": "One", "source": "found", "state": "connected", "signed_in": False,
                                "sign_in": "run one login"}]}})
        self.assertEqual([rows[index] for index in headers], ["Channels", "MCP servers", "External agents"])
        text = "\n".join(rows)
        self.assertRegex(text, r"My account +Example Chat +not connected +· the login is refused · dm pairing")
        self.assertIn("Sam · 2 messages · waiting", text)
        self.assertRegex(text, r"files +2/3 tools +node server.js")
        self.assertRegex(text, r"Linear +sign-in needed +https://mcp.linear.app/mcp")
        self.assertIn(("directory", "mcp"), items)
        self.assertRegex(text, r"One +found +connected +not signed in")
        self.assertEqual([item for item in items if item[0] == "add"],
                         [("add", "channels"), ("add", "mcp"), ("add", "acp")])

    def test_nothing_connected_and_a_route_that_fails_still_read(self):
        rows, headers, items = connectors.listing({"channels": {**CHANNELS, "kinds": [], "mcp": [], "channels": []},
                                                   "mcp": {"servers": []}, "acp": ValueError("no registry")})
        text = "\n".join(rows)
        self.assertIn("＋ Add a channel (no channel module is installed)", text)
        self.assertIn("could not be read: no registry", text)

    async def test_adding_a_channel_asks_what_its_package_declares(self):
        client = Client({"post:channels": {"account": "example-2"}})
        asked = []

        async def ask(title, default="", **options):
            asked.append((title, options.get("secret", False)))
            return {"Server address": "wss://chat.example", "Token": "s3cret"}[title]

        with self.waits(), mock.patch.object(connectors, "_login") as login, mock.patch.object(views, "choose", side_effect=answered(0, 1, 1)), \
                mock.patch.object(views, "ask", side_effect=ask):
            await connectors._add_channel(None, client, CHANNELS, lambda text: None)
        self.assertEqual(client.posted[0], ("channels", {"action": "add", "kind": "example", "values": {
            "dm": "open", "server": "wss://chat.example", "quiet": True, "token": "s3cret"}}))
        self.assertEqual(asked, [("Server address", False), ("Token", True)])   # the secret is not shown as it is typed
        self.assertEqual(login.await_args.args[1], "example-2")

    async def test_a_server_of_tools_is_added_in_the_same_way(self):
        client = Client({"post:channels": {"account": "mcp-notes"}})
        with self.waits(), mock.patch.object(connectors, "_login"), mock.patch.object(views, "choose", side_effect=answered(1)), mock.patch.object(views, "ask", side_effect=answered("k3y")):
            await connectors._add_channel(None, client, CHANNELS, lambda text: None)
        self.assertEqual(client.posted, [("channels", {"action": "add", "kind": "mcp-notes", "values": {"KEY": "k3y"}})])

    async def test_who_comes_in_and_what_the_agent_may_do_is_decided(self):
        row = CHANNELS["channels"][0] | {"people": [{"participant": {"platform": "example-1", "account": "lin"}, "name": "Lin"}], "groups": [{"group": "group:7", "name": "Tea", "hears": "all"}],
                                         "known_groups": [{"id": "group:7", "name": "Tea"}, {"id": "group:8", "name": "Cake"}]}
        rules = {"objects": [{"object": "/App/example-1", "programs": {"send": "agent", "admit": "nobody"}}]}
        client = Client({"channels": {"channels": [row]}, "consent": rules, "post:consent": {"entered": True}})

        def decided():
            found, client.posted = [(body["kind"], body["content"]) for name, body in client.posted if name == "consent" and body["object"] == "/App/example-1"], []
            return found

        with self.waits():
            with mock.patch.object(views, "choose", side_effect=answered(0)) as asked:  # what was said is shown where it is asked
                await connectors._asks(client, row, row["asking"][0])
            self.assertIn("hello?", asked.call_args.kwargs["text"])
            self.assertEqual(decided(), [("admit", {"request": "request-1", "admitted": True})])
            # everyone; ask before each; Lin no more; of Tea only mentions; Cake too
            with mock.patch.object(views, "choose", side_effect=answered(0, 2, 2, 3, 0, 4, 1, 5)):
                await connectors._who(client, "example-1")
            self.assertEqual(decided(), [("admission", {"people": "everyone"}), ("admission", {"each": True}), ("admit", {"people": [{"platform": "example-1", "account": "lin"}], "admitted": False}),
                                         ("admission", {"hears": {"group:7": "addressed"}}), ("admit", {"groups": ["group:8"]})])
            with mock.patch.object(views, "choose", side_effect=answered(0, 1)):
                await connectors._rules(client, "example-1")
            self.assertEqual(decided(), [("withdraw", {"program": "send"}), ("allow", {"program": "admit"})])
            client.answers["post:consent"] = {"entered": False, "waits": False, "reason": "'receive' of '/App': ValueError: it is not listed"}
            with mock.patch.object(views, "choose", side_effect=answered(0)), self.assertRaisesRegex(ValueError, "^it is not listed$"):
                await connectors._asks(client, row, row["asking"][0])

    async def test_without_a_channel_package_adding_says_where_channels_come_from(self):
        read = []

        async def reader(title, text, **options):
            read.append(text)

        with mock.patch.object(views, "read", side_effect=reader):
            await connectors._add_channel(None, Client(), {"kinds": [], "from": CHANNELS["from"]}, lambda text: None)
        self.assertEqual(read, ["Channels come from channel packages: harness install NAME."])

    async def test_an_mcp_server_is_added_by_command_or_address_and_then_connected(self):
        host, notes = Host(), []
        with self.waits():
            with mock.patch.object(views, "ask", side_effect=answered("python -m server --root .", "files", "API_KEY=k1")):
                await connectors._add_server(host, None, {}, notes.append)
            with mock.patch.object(views, "ask", side_effect=answered("https://mcp.example/mcp", "", "")):
                await connectors._add_server(host, None, {}, notes.append)
        self.assertEqual(host.posted[0], ("/api/app/mcp", {"action": "add", "name": "files", "command": "python",
                                                           "args": ["-m", "server", "--root", "."], "env": {"API_KEY": "k1"}}))
        self.assertEqual(host.posted[1], ("/api/app/mcp", {"action": "test", "name": "files"}))
        self.assertEqual(host.posted[2], ("/api/app/mcp", {"action": "add", "name": "", "url": "https://mcp.example/mcp"}))
        self.assertEqual(notes, ["Connected files · 2 tools", "Connected example · 2 tools"])

    async def test_the_json_other_tools_keep_is_added_asking_what_it_leaves_to_fill_in(self):
        host, notes, asked = Host(), [], []
        host.parsed = [{"name": "gh", "title": "GitHub", "command": "npx", "args": ["-y", "gh-mcp"], "env": {"TOKEN": ""},
                        "needs": ["TOKEN"], "exists": False},
                       {"name": "files", "title": "files", "command": "files-server", "args": [], "env": {}, "needs": [],
                        "exists": True}]

        async def ask(title, default="", **options):
            asked.append((title, options.get("secret", False)))
            return {t("connect", "target"): '{"mcpServers": {}}', "GitHub: TOKEN": "t0k"}[title]

        with self.waits(), mock.patch.object(views, "ask", side_effect=ask):
            await connectors._add_server(host, None, {}, notes.append)
        self.assertEqual(host.posted[0], ("/api/app/mcp", {"action": "parse", "json": '{"mcpServers": {}}'}))
        self.assertEqual(host.posted[1], ("/api/app/mcp", {"action": "add", "name": "gh", "title": "GitHub", "command": "npx",
                                                           "args": ["-y", "gh-mcp"], "env": {"TOKEN": "t0k"}}))
        self.assertEqual(asked[-1], ("GitHub: TOKEN", True))
        self.assertEqual(notes, ["Added gh · skipped files (there is one already) · t in /mcp tests it"])

    async def test_a_server_of_the_directory_is_added_with_its_key_or_its_sign_in(self):
        host, notes = Host(), []
        with self.waits(), mock.patch.object(views, "choose", side_effect=answered(1)), \
                mock.patch.object(views, "ask", side_effect=answered("k3y")) as asked:
            await connectors._add_from_directory(host, notes.append)
        self.assertEqual(asked.call_args.kwargs.get("secret"), True)            # a key is not shown as it is typed
        self.assertEqual(host.posted[0], ("/api/app/mcp", {"action": "install", "name": "brave-search",
                                                           "values": {"BRAVE_API_KEY": "k3y"}, "open": True}))
        self.assertEqual(notes, ["Connected Brave Search · 2 tools"])
        # One that signs in: the host opens the browser, the terminal waits until it has signed in.
        host.posted.clear()
        notes.clear()
        host.signed_in_after = 1

        async def working(title, function, **options):
            return function(lambda text: None), None

        with self.waits(), mock.patch.object(views, "choose", side_effect=answered(0)), \
                mock.patch.object(views, "working", side_effect=working), mock.patch.object(connectors.time, "sleep"):
            await connectors._add_from_directory(host, notes.append)
        self.assertEqual(host.posted[0], ("/api/app/mcp", {"action": "install", "name": "linear", "values": {}, "open": True}))
        self.assertEqual(notes, ["Connected Linear · 2 tools"])

    async def test_a_command_of_the_registry_is_added_only_once_it_is_confirmed(self):
        host, notes, questions = Host(), [], []
        host.registry = [{"name": "io.github.someone/weather", "title": "weather", "by": "io.github.someone",
                          "command": "npx", "args": ["-y", "weather-mcp"], "inputs": [], "installed": None,
                          "source": "registry"}]

        async def confirm(title, text="", **options):
            questions.append((title, text))
            return answers.pop(0)

        answers = [False, True]
        for _ in range(2):
            with self.waits(), mock.patch.object(views, "choose", side_effect=answered(2, 0)), \
                    mock.patch.object(views, "ask", side_effect=answered("weather")), \
                    mock.patch.object(views, "confirm", side_effect=confirm):
                await connectors._add_from_directory(host, notes.append)
            if not host.posted:
                self.assertEqual(notes, [])                                      # no: nothing is added
        self.assertEqual(questions[0], ("weather runs npx -y weather-mcp on this computer",
                                        "Published by io.github.someone"))
        self.assertEqual(host.posted[0], ("/api/app/mcp", {"action": "install", "entry": host.registry[0], "values": {},
                                                           "open": True}))
        self.assertEqual(notes, ["Connected weather · 2 tools"])

    async def test_a_servers_tools_are_turned_off_and_on_and_it_is_changed_keeping_its_secrets(self):
        host = Host()
        row = {"name": "files", "title": "files", "transport": "stdio", "command": "files-server", "args": ["/data"],
               "env": ["API_KEY", "OLD"], "headers": [], "tools_off": [],
               "checked": {"ok": True, "tools": [{"name": "convert", "description": "Convert"}, {"name": "drop"}]}}
        with self.waits(), mock.patch.object(views, "choose", side_effect=answered(1, 1, None)):
            await connectors._tools(host, row)
        self.assertEqual([body["off"] for _, body in host.posted], [["drop"], []])
        host.posted.clear()
        with self.waits(), mock.patch.object(views, "ask", side_effect=answered("Files", "files-server /data", "API_KEY NEW=x")):
            await connectors._edit(host, row, lambda text: None)
        self.assertEqual(host.posted, [("/api/app/mcp", {"action": "update", "name": "files", "title": "Files",
                                                         "env": {"API_KEY": None, "NEW": "x"}})])

    async def test_a_server_of_the_harness_changes_only_its_name_and_its_secrets(self):
        host = Host()
        mailbox = {"name": "qq", "title": "Email (IMAP)", "transport": "stdio", "builtin": "mail", "command": "python",
                   "args": ["-m", "harness.services.mail", "imap", "me@qq.com"], "env": ["MAIL_PASSWORD"], "headers": []}
        with self.waits(), mock.patch.object(views, "ask", side_effect=answered("QQ Mail", "MAIL_PASSWORD=n3w")) as asked:
            await connectors._edit(host, mailbox, lambda text: None)
        self.assertEqual(asked.call_count, 2)                         # its name and its secrets: no command
        self.assertEqual(host.posted, [("/api/app/mcp", {"action": "update", "name": "qq", "title": "QQ Mail",
                                                         "env": {"MAIL_PASSWORD": "n3w"}})])
        host.posted.clear()
        gmail = {**mailbox, "name": "gmail", "title": "Gmail", "args": ["-m", "harness.services.mail", "gmail"], "env": []}
        with self.waits(), mock.patch.object(views, "ask", side_effect=answered("Mail")) as asked:
            await connectors._edit(host, gmail, lambda text: None)
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(host.posted, [("/api/app/mcp", {"action": "update", "name": "gmail", "title": "Mail", "env": {}})])

    def waits(self):
        async def wait(title, call):
            return call()

        return mock.patch.object(views, "_load", side_effect=wait)

    def test_the_terminal_names_no_channel(self):
        names = re.compile(r"\b(qq|onebot|wechat|weixin|telegram|discord|slack|whatsapp|feishu|lark|dingtalk)\b",
                           re.IGNORECASE)
        folder = Path(life_view.__file__).parent
        found = [f"{path.name}:{number}" for path in sorted(folder.glob("*.py"))
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if names.search(line)]
        self.assertEqual(found, [])


class WorldTests(unittest.IsolatedAsyncioTestCase):
    """What is written in the rows is agent_text.py (test_frontend_words); here is how they are walked and opened."""
    FOUND = {"rewrites": 2, "nodes": [
        {"node": "/Agent/behavior_tree/1", "kind": "Selector", "condition": [], "children": ["1", "2"]},
        {"node": "/Agent/behavior_tree/1/1", "kind": "leaf", "rewritten": 4, "action": {"kind": "wake", "before": [{"path": "/Agent", "program": "look", "arguments": {}}]},
         "condition": [{"item": "cause", "direction": "not below", "threshold": 40.25}]},
        {"node": "/Agent/behavior_tree/1/2", "kind": "leaf", "action": {"kind": "nothing"},
         "condition": [{"item": {"what": "external event chat/message", "in": "/App/chat"}, "direction": "not above", "threshold": 3}]}]}

    async def test_the_nodes_are_in_the_order_they_are_walked_under_the_one_that_contains_them(self):
        shown, picks = [], iter([("enter", 1), None])

        async def browse(title, rows, **options):
            shown.append((title, rows, options["current"]))
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch.object(views, "read", new=mock.AsyncMock()) as read:
            await world.tree_view(Client({"behavior_tree": self.FOUND}))
        self.assertEqual(shown[0], ("Behavior tree · work", [
            "1  Selector  ·  2 rewrites", "  1  Leaf  ·  Whatever arrived not below 40.25  ·  Wake the model  ·  Rewritten",
            "  2  Leaf  ·  Message arrived /App/chat/* not above 3  ·  Nothing"], 0))
        self.assertEqual(shown[1][2], 1)  # back on the one that was open
        self.assertEqual(read.await_args.args[0], "/Agent/behavior_tree/1/1")
        self.assertIn("Wake the model\n  /Agent look", read.await_args.args[1])

    async def test_the_blackboard_is_as_it_is_now_and_is_read_again(self):
        values, shown, picks = iter([40, 30.5]), [], iter([("r", 0), None])
        client = Client({"blackboard": lambda query: {"items": [{"what": "remaining quota", "object": None, "value": next(values)},
                                                                {"what": "signal received", "object": "/App/chat", "value": 2}], "came": [1]}})

        async def browse(title, rows, **_):
            shown.append((title, rows))
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse):
            await world.blackboard_view(client)
        self.assertEqual(shown, [("Blackboard · work", ["Remaining quota  40", "Signal received   2  /App/chat  · This tick"]),
                                 ("Blackboard · work", ["Remaining quota  30.5", "Signal received     2  /App/chat  · This tick"])])

    async def test_the_records_that_contain_what_is_typed(self):
        asked, shown = [], []
        client = Client({"memory": lambda query: asked.append(query.get("text")) or {"records": [{"record": "/Agent/memory/3", "time": 1.0, "text": "Fridays"}] if query.get("text") else [], "before": None}})
        picks = iter([("/", None), None])

        async def browse(title, rows, **_):
            shown.append((title, len(rows)))
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch.object(views, "ask", side_effect=answered("friday")):
            await world.memory_view(client)
        self.assertEqual((asked, shown), ([None, "friday"], [("Memory · work", 0), ("Memory · work · friday", 1)]))

    async def test_the_memory_is_read_from_the_last_record_on(self):
        pages = {None: {"records": [{"record": "/Agent/memory/3", "time": 1.0, "text": "The report\nis on Fridays"}], "before": 3},
                 3: {"records": [{"record": "/Agent/memory/2", "time": 1.0, "node": "/Agent/behavior_tree/1/2", "result": None,
                                  "cause": {"what": "message", "object": "/App/chat/a/1", "value": 9}}], "before": None}}
        client = Client({"memory": lambda query: pages[query["before"]]})
        shown, read = [], []
        picks = iter([("enter", 0), ("enter", 1), None])   # the record, then what follows it

        async def browse(title, rows, **options):
            shown.append(rows)
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse), \
                mock.patch.object(views, "read", new=mock.AsyncMock(side_effect=lambda *given: read.append(given))):
            await world.memory_view(client)
        when = formats.when(1.0)
        self.assertEqual(shown[0], [f"{when:<16} The report is on Fridays", "More…"])
        self.assertEqual(shown[-1][1:], [f"{when:<16} 2  ·  message /App/chat/a/1 9  ·  In progress"])
        self.assertIn("The report\nis on Fridays", read[0][1])


class StatusTests(unittest.TestCase):
    def test_spending_in_the_status_line(self):
        self.assertEqual(life_view.spend({"spent_today": 0.4567, "quota": {"limit": None, "left": 100}}), ["$0.46 today"])
        self.assertEqual(life_view.spend({"spent_today": 0.4567, "quota": {"limit": 5.0, "left": 90}}), ["$0.46 today", "24-hour limit $5"])
        self.assertEqual(life_view.spend({"budget_available": False, "spent_today": None, "quota": {"limit": 5.0, "left": 90}}), ["24-hour limit $5"])


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    SCHEMA = {"approvals": {"programs": {"name": "approvals.programs", "title": {"en": "What programs may do"},
                                         "about": {"en": "beyond their own folder"}, "type": "choice",
                                         "choices": ["ask_each", "allow"],
                                         "labels": {"ask_each": {"en": "Ask each time"}, "allow": {"en": "Allow"}},
                                         "scope": "global", "default": "ask_each"}},
              "agent": {"hours": {"name": "agent.hours", "title": {"en": "Hours"}, "about": {"en": "hours"},
                                         "type": "float", "scope": "identity", "default": 2.0},
                        "cautious": {"name": "agent.cautious", "title": {"en": "Cautious"}, "about": {"en": ""},
                                      "type": "bool", "scope": "identity", "default": True}},
              "general": {"theme": {"name": "general.theme", "title": {"en": "Theme"}, "about": {"en": ""}, "type": "choice",
                                    "choices": ["system"], "scope": "global", "default": "system"}}}

    def test_rows_have_titles_pages_and_values_in_words(self):
        rows = tui_settings.settings_rows(self.SCHEMA, {"approvals": {"programs": "allow"}}, {"agent.hours": 5.0})
        self.assertEqual([(row["page"], row["title"], tui_settings.shown(row["description"], row["value"]), row["scope"])
                          for row in rows],
                         [("Command-line Tasks", "What programs may do", "Allow", "global"),
                          ("Profile", "Cautious", "on", "identity"),
                          ("Profile", "Hours", "5.0", "identity")])   # the page's looks are left out
        only = tui_settings.settings_rows(self.SCHEMA, {}, None, pages=("General",))
        self.assertEqual(only, [])

    def test_a_setting_sits_on_the_page_the_app_has_it_on(self):
        for name, page in (("agent.autostart", "general"), ("access.capabilities", "tools"), ("limits.max_steps", "safety"),
                           ("physical.level", "safety"), ("privacy.level", "safety"), ("agent.model", "profile"),
                           ("model.reasoning_effort", "model"), ("learning.mode", "skills"),
                           ("packages.registry", "packages"), ("data.keep_days", "about"),
                           ("workspace.workers", "safety")):
            self.assertEqual(tui_settings.page_of(name), page, name)

    def test_what_is_not_shown_is_left_out_and_advanced_ones_come_last_on_their_page(self):
        schema = {"model": {"vision": {"title": {"en": "Vision model"}, "type": "text", "advanced": True, "shown": True},
                            "think_interval": {"title": {"en": "Think interval"}, "type": "int", "shown": False},
                            "reasoning_effort": {"title": {"en": "Reasoning effort"}, "type": "choice", "choices": ["default"],
                                                 "shown": True, "advanced": False}}}
        rows = tui_settings.settings_rows(schema, {})
        self.assertEqual([(row["name"], row["advanced"]) for row in rows],
                         [("model.reasoning_effort", False), ("model.vision", True)])

    def test_every_setting_of_the_core_has_a_title_and_a_page(self):
        rows = tui_settings.settings_rows(tui_settings.described(), {})
        self.assertTrue(rows)
        self.assertTrue(all(row["title"] and row["page"] for row in rows))
        self.assertIn("terminal.editor_mode", [row["name"] for row in rows])

    async def test_settings_show_only_the_hint_in_the_list_and_editor(self):
        spec = dict(self.SCHEMA["approvals"]["programs"], hint={"en": "Commands and network access"})
        schema = {"approvals": {"programs": spec}}
        store = mock.Mock()
        store.get.return_value = {"general": {"language": "en"}}
        with mock.patch("harness.settings.Settings", return_value=store), \
                mock.patch.object(tui_settings, "described", return_value=schema), \
                mock.patch.object(views, "choose", side_effect=[0, None, None]) as choose:
            await tui_settings.config_view("unused")
        listing, editor, _ = choose.call_args_list
        self.assertEqual(listing.kwargs["about"], [spec["hint"]["en"]])
        self.assertEqual(editor.kwargs["text"], spec["hint"]["en"])
        self.assertIn(spec["about"]["en"], listing.kwargs["keywords"][0])
        self.assertIn(spec["name"], listing.kwargs["keywords"][0])

    async def test_input_format_only_appears_as_an_editable_field_placeholder(self):
        spec = {"type": "int", "title": {"en": "Limit"}, "placeholder": {"en": "0 means no limit"}}
        store = mock.Mock()
        store.get.return_value = {"general": {"language": "en"}, "limits": {"max_steps": 4}}
        with mock.patch("harness.settings.Settings", return_value=store), \
                mock.patch.object(tui_settings, "described", return_value={"limits": {"max_steps": spec}}), \
                mock.patch.object(views, "choose", side_effect=[0, None]) as choose, \
                mock.patch.object(views, "ask", return_value=None) as ask:
            await tui_settings.config_view("unused")
        listing = choose.call_args_list[0]
        self.assertEqual(listing.kwargs["about"], [""])
        self.assertIn("0 means no limit", listing.kwargs["keywords"][0])
        self.assertEqual(ask.call_args.args, ("Limit", "4"))
        self.assertEqual(ask.call_args.kwargs["placeholder"], "0 means no limit")

    async def test_settings_can_filter_on_the_reference_without_displaying_it(self):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            pipe.send_text("web TAVILY\r")
            result = await asyncio.wait_for(views.choose("Settings", ["Language", "Web search"],
                                                         keywords=["", "TAVILY_API_KEY"]), 3)
        self.assertEqual(result, 1)

    async def test_an_identitys_setting_is_written_for_the_identity_and_a_choice_by_its_name(self):
        client = Client({"settings": {"values": {"agent.hours": 2.0, "agent.cautious": True},
                                      "schema": {name: description for section in ("agent",)
                                                 for name, description in ((f"{section}.{key}", value)
                                                                           for key, value in self.SCHEMA[section].items())}}})
        store = mock.Mock()
        store.get.return_value = {"general": {"language": "en"}, "approvals": {"programs": "ask_each"}}
        chosen = []

        async def choose(title, rows, **options):
            chosen.append((title, rows))
            # index 0 is [Scope], index 1 is approvals.programs, index 3 is agent.hours
            return {0: 3, 1: None}.get(len(chosen) - 1) if title == "Settings" else 1

        with mock.patch("harness.settings.Settings", return_value=store), \
                mock.patch.object(tui_settings, "described", return_value={"approvals": self.SCHEMA["approvals"]}), \
                mock.patch.object(views, "choose", side_effect=choose), mock.patch.object(views, "ask", side_effect=answered("3.5")):
            changed = await tui_settings.config_view("unused", client)
        self.assertIn("Command-line Tasks › What programs may do", chosen[0][1][1])
        self.assertTrue(chosen[0][1][1].rstrip().endswith("Ask each time"))
        self.assertEqual(client.posted, [("settings", {"key": "agent.hours", "value": 3.5})])
        store.update.assert_not_called()
        self.assertEqual(changed, ["Hours (agent.hours) = 3.5"])

    def test_deleting_an_identity_lists_what_goes_with_it(self):
        host = mock.Mock()
        host.get.side_effect = lambda path: {"chats": [{"title": "Main conversation"}, {"title": "Trip"}]} if "chats" in path \
            else {"channels": [{"account": "example-1"}]} if "channels" in path else {"cost_usd": 1.25, "calls": {"total": 40}}
        text = tui_settings._goes_with(host, "work")
        self.assertIn("conversations 2: Main conversation, Trip", text)
        self.assertIn("channels 1: example-1", text)
        self.assertIn("last 30 days $1.25, 40 calls", text)
        self.assertTrue(all("identity=work" in call.args[0] for call in host.get.call_args_list))

    async def test_a_new_identity_is_made_with_the_one_form(self):
        host = mock.Mock()
        host.get.side_effect = lambda path: [{"id": "neon", "name": "Neon", "current": True}] if path.endswith("/identities") else {}
        picks, options = iter([("n", 0), None]), []

        async def browse(title, rows, **given):
            options.append(given)
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch("harness.tui.new_agent.new_agent", new=mock.AsyncMock()) as form:
            await tui_settings.identities_view(host, "neon")
        self.assertEqual((form.await_args.args[0], list(options[0]["keys"])), (host, ["n", "r", "p", "x"]))

    async def test_an_identity_that_is_paused_is_shown_so_and_goes_on(self):
        host = mock.Mock()
        host.get.side_effect = lambda path: [{"id": "neon", "name": "Neon", "current": True, "paused": True}, {"id": "ada", "name": "Ada"}] if path.endswith("/identities") else {}
        picks, shown = iter([("p", 0), None]), []

        async def browse(title, rows, **given):
            shown.append(rows)
            return next(picks)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch.object(views, "confirm", side_effect=AssertionError("going on asks nothing")):
            await tui_settings.identities_view(host, "neon")
        self.assertEqual([word("life", "paused") in row for row in shown[0]], [True, False])
        host.post.assert_called_once_with("/api/agent/resume", {"identity": "neon"})


class NewAgentTests(unittest.IsolatedAsyncioTestCase):
    """The form for a new agent (new_agent.py): what it shows is what the host says there is to choose."""

    NAMED = {name: {"zh": name, "en": name} for name in ("Title", "Called", "Look", "Runs on", "Who", "Mood", "Tags", "You", "Folder", "Money", "Red", "Calm", "Dry")}
    OFFERED = {"title": NAMED["Title"], "fields": [
        {"id": "name", "kind": "text", "label": NAMED["Called"], "required": True}, {"id": "avatar", "kind": "avatar", "label": NAMED["Look"], "options": [{"id": "red", "label": NAMED["Red"]}]},
        {"id": "text", "kind": "persona", "label": NAMED["Who"]}, {"id": "limit", "kind": "money", "label": NAMED["Money"], "more": True}],
        "persona": [{"id": "mood", "kind": "one", "label": NAMED["Mood"], "value": "calm", "options": [{"id": "calm", "label": NAMED["Calm"]}, {"id": "dry", "label": NAMED["Dry"]}]},
                    {"id": "tags", "kind": "some", "most": 1, "label": NAMED["Tags"], "value": [], "options": [{"id": "calm", "label": NAMED["Calm"]}, {"id": "dry", "label": NAMED["Dry"]}]},
                    {"id": "you", "kind": "text", "label": NAMED["You"], "value": "Alex"}]}

    async def form(self, picks, answers, post=None):
        from harness.tui.new_agent import new_agent

        host, lists, picks = mock.Mock(), [], iter(picks)
        host.get.return_value = self.OFFERED
        host.post.side_effect = post or (lambda path, body, *_: {"text": "Drafted."} if path.endswith("presets") else {"identity": "ada", "name": "Ada"})
        self.tops = []

        async def browse(title, rows, **given):
            lists.append((title, [getattr(row, "text", row) for row in rows]))
            self.tops.append("".join(part for _, part in given.get("top") or ()))
            picked = next(picks)
            return None if picked is None else ("enter", picked)

        with mock.patch.object(views, "browse", side_effect=browse), mock.patch.object(views, "ask", side_effect=answered(*answers)):
            made = await new_agent(host)
        return made, host, lists

    async def test_what_is_chosen_is_sent_as_it_is(self):
        made, host, lists = await self.form([0, 4, 4, 5], ["Ada", "7"])
        self.assertEqual(made, {"id": "ada", "name": "Ada"})
        self.assertEqual((lists[0][0], [row.split("  ")[0] for row in lists[0][1]]), ("Title", ["Called", "Look", "Who", "Write it for me…", "More", "Create"]))
        self.assertEqual([row.split("  ")[0] for row in lists[2][1]], ["Called", "Look", "Who", "Write it for me…", "Money", "Create"])
        self.assertEqual(host.post.call_args.args[:2], ("/api/agent/identity", {"action": "new", "lang": "en", "name": "Ada", "limit": 7.0}))

    async def test_a_persona_is_drafted_from_the_choices(self):
        made, host, _ = await self.form([0, 2, 3, 3, 5], ["Ada", "Mine.", None])
        self.assertEqual([call.args[:2] for call in host.post.call_args_list], [
            ("/api/agent/presets", {"action": "synthesize", "persona": {"mood": "calm", "tags": [], "you": "Alex"}, "name": "Ada", "lang": "en"}),
            ("/api/agent/identity", {"action": "new", "lang": "en", "name": "Ada", "text": "Drafted.\n\nMine."})])

    async def test_a_name_that_is_needed_is_asked_for_and_a_refusal_keeps_what_was_chosen(self):
        answers = iter([ValueError("no"), {"identity": "ada", "name": "Ada"}])

        def post(*_):
            if isinstance(answer := next(answers), Exception):
                raise answer
            return answer

        made, host, _ = await self.form([5, 5, 5], ["Ada"], post)
        self.assertEqual((made["id"], self.tops, host.post.call_count), ("ada", ["", "", "✗ It was not created. Try again"], 2))
        self.assertEqual(host.post.call_args_list[0], host.post.call_args_list[1])

    async def test_left_nothing_is_made(self):
        made, host, _ = await self.form([None], [])
        self.assertIsNone(made)
        host.post.assert_not_called()


class AskTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_text_that_cannot_be_is_said_and_typing_goes_on(self):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        async def check(text):
            return "Taken" if text == "Nova" else ""

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            real, apps = views.Application, []
            with mock.patch.object(views, "Application", side_effect=lambda *a, **k: apps.append(real(*a, **k)) or apps[-1]):
                task = asyncio.ensure_future(views.ask("Name", check=check))
                await asyncio.sleep(0.1)
                pipe.send_text("Nova\r")
                await asyncio.sleep(0.2)
                said = apps[0].layout.container.children[2]
                self.assertFalse(task.done())
                self.assertEqual((said.filter(), said.content.content.text()), (True, [("class:error", "✗ Taken")]))
                pipe.send_text(" 2")
                await asyncio.sleep(0.1)
                self.assertFalse(said.filter())
                pipe.send_text("\r")
                self.assertEqual(await asyncio.wait_for(task, 3), "Nova 2")


class BrowseTests(unittest.IsolatedAsyncioTestCase):
    async def test_named_keys_come_back_with_the_row_and_an_empty_list_says_so(self):
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            task = asyncio.ensure_future(views.browse("Calendar", ["Thu", "an entry"], headers=[0], keys={"x": "remove"}, also={"delete": "x"}))
            await asyncio.sleep(0.1)
            pipe.send_text("\x1b[3~")   # Delete
            self.assertEqual(await asyncio.wait_for(task, 3), ("x", 1))
            real, apps = views.Application, []
            with mock.patch.object(views, "Application", side_effect=lambda *a, **k: apps.append(real(*a, **k)) or apps[-1]):
                task = asyncio.ensure_future(views.browse("Calendar", [], keys={"c": "create"}, empty="Nothing on the calendar."))
                await asyncio.sleep(0.1)
                shown = "".join(text for _, text in apps[0].layout.container.children[2].content.text())
                pipe.send_text("c")
                self.assertEqual(await asyncio.wait_for(task, 3), ("c", None))
            self.assertIn("Nothing on the calendar.", shown)


if __name__ == "__main__":
    unittest.main()
