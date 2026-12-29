"""The terminal chat on the host's routes: the model's options, the settings by the host, /settings
of an identity, and pty.py where there is no pseudo-terminal."""

import asyncio
import importlib
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401
from harness.problems import Problem
from harness.tui import agent as life, pty as tui_pty, settings as tui_settings, views
from harness.tui.chat import Chat


class FakeHost:
    def __init__(self, *, models=None, app_settings=None, agent_settings=None):
        self.models_data = list(models or [])
        self.app_settings_data = app_settings or {"values": {}, "schema": {}}
        self.agent_settings_data = agent_settings or {"values": {}, "schema": {}}
        self.calls = []

    def get(self, path, timeout=None):
        parts = urlsplit(path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append(("GET", parts.path, query))
        if parts.path == "/api/app/models":
            return {"models": list(self.models_data)}
        if parts.path == "/api/app/settings":
            return dict(self.app_settings_data)
        if parts.path == "/api/agent/settings":
            return dict(self.agent_settings_data)
        return {}

    def post(self, path, body=None, timeout=None):
        body = dict(body or {})
        self.calls.append(("POST", path, body))
        if path == "/api/app/settings":
            for sec, vals in body.items():
                if isinstance(vals, dict):
                    self.app_settings_data.setdefault("values", {}).setdefault(sec, {}).update(vals)
            return {"values": self.app_settings_data.get("values", {})}
        if path == "/api/agent/settings":
            key = body.get("key")
            self.agent_settings_data.setdefault("values", {})[key] = body.get("value")
            return dict(self.agent_settings_data)
        return {}

    def posted(self, path):
        return [body for method, p, body in self.calls if method == "POST" and p == path]


def make_agent_chat(host, *, model=None, model_options=None):
    chat = Chat.__new__(Chat)
    chat.host = host
    chat.identity = {"id": "main", "name": "Main"}
    conv = life.AgentChat(host, chat.identity)
    conv.model = model
    conv.model_options = model_options
    chat.conversation = conv
    chat.generation = 1
    chat.waiting = None
    chat.status = "IDLE"
    chat.model = model or "Model A"
    chat.model_entry = model
    chat.model_effort = None
    chat.model_options = model_options
    chat.level = "ask_once_session"
    chat.vim = False
    chat.seen = []
    chat.answers = []
    chat.printed = []
    chat.notes = []
    chat.sent = []
    chat.echoed = []
    chat.ask = None
    chat.live = None
    chat.keymap = None
    chat.lanes = SimpleNamespace(add=lambda r: None)
    chat.app = SimpleNamespace(invalidate=lambda: None, create_background_task=None)
    chat._tasks = []
    chat.app.create_background_task = lambda coro: chat._tasks.append(asyncio.create_task(coro))
    chat._later = lambda fn, *a, **kw: fn(*a, **kw)
    chat._print = lambda *items: chat.printed.extend(items)
    chat.note = lambda text, style="dim": chat.notes.append((str(text), style))
    chat.problem = lambda err, lead="": chat.notes.append((f"{lead}{err}", "red"))
    chat._background = lambda fn, *a, **kw: fn(*a, **kw)
    chat._refresh_next_model = lambda **kw: True
    chat._read_settings = lambda: None
    chat.send = lambda text, *a, **kw: chat.sent.append(text)

    async def fake_view(coro):
        return await coro

    chat._view = fake_view
    return chat


class PtyTests(unittest.TestCase):

    def test_pty_import_safe_and_raises_problem_without_posix_termios(self):
        reloaded = importlib.reload(tui_pty)
        with mock.patch.object(reloaded, "termios", None), mock.patch.object(reloaded, "tty", None):
            with self.assertRaises(Problem) as ctx:
                reloaded.attach(SimpleNamespace(), SimpleNamespace())
            self.assertEqual(ctx.exception.code, "pty_unavailable")


class ModelOptionsAndHostConsolidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_acp_model_options_configure_persist_and_status_display(self):
        acp_model = {
            "id": "m-acp",
            "name": "Cursor Agent",
            "provider": "acp:cursor",
            "model": "grok-4",
            "base_url": "",
            "enabled": True,
            "efforts": ["medium", "high"],
            "options": [
                {
                    "id": "context",
                    "name": "Context",
                    "default": "128k",
                    "options": [{"value": "128k", "name": "128K"}, {"value": "256k", "name": "256K"}],
                },
                {
                    "id": "fast",
                    "name": "Fast mode",
                    "default": "false",
                    "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "On"}],
                },
            ],
        }
        host = FakeHost(models=[acp_model])
        chat = make_agent_chat(host, model="m-acp")

        # Configure interactively via /model options: pick option 0 (Context), choice 2 (256K; index 0 is Default), then Esc
        picks = iter([0, 2, None])
        with mock.patch.object(views, "choose", new=mock.AsyncMock(side_effect=lambda *a, **kw: next(picks))):
            chat.do_model("options")
            await asyncio.gather(*chat._tasks)
        model_posts = [b for b in host.posted("/api/agent/chats") if b.get("action") == "model"]
        self.assertEqual(model_posts[-1]["model_options"], {"context": "256k"})
        self.assertEqual(chat.conversation.model_options, {"context": "256k"})
        self.assertEqual(chat.model_options, {"context": "256k"})

        # Inline /model fast=true merges with existing options
        chat._tasks.clear()
        chat.do_model("fast=true")
        await asyncio.gather(*chat._tasks)
        self.assertEqual(chat.conversation.model_options, {"context": "256k", "fast": "true"})

        # /status displays active model_options
        with mock.patch("harness.providers.load", side_effect=ValueError("skip")), \
                mock.patch.object(chat, "_host", return_value=None):
            lines = chat._status_lines()
        self.assertTrue(any("Model options" in ln and "context=256k" in ln and "fast=true" in ln for ln in lines))


    async def test_host_api_consolidation_for_settings_mode_and_models(self):
        host = FakeHost(
            app_settings={"values": {"approvals": {"programs": "allow", "mode": "ask"}, "terminal": {"editor_mode": "vim"}}},
            models=[{"id": "m-host", "name": "Host Model", "provider": "openai", "model": "gpt-5", "base_url": "", "enabled": True}],
        )
        chat = make_agent_chat(host)
        # Re-bind real _read_settings on chat and test Host API read
        chat._read_settings = Chat._read_settings.__get__(chat, Chat)
        with mock.patch("harness.settings.Settings", side_effect=AssertionError("should read from host")):
            chat._read_settings()
        self.assertEqual(chat.level, "allow")
        self.assertEqual(chat.exec_mode, "ask")
        self.assertTrue(chat.vim)

        # Non-AgentChat mode update with host connected uses /api/app/settings instead of local disk
        chat.conversation = None
        with mock.patch("harness.settings.Settings", side_effect=AssertionError("should write via host")):
            chat.do_mode("full")
        self.assertEqual(host.posted("/api/app/settings")[-1], {"approvals": {"mode": "full"}})
        self.assertEqual(chat.exec_mode, "full")

        # /model reads catalog from /api/app/models when host is connected
        with mock.patch("harness.model_list.models", side_effect=AssertionError("should use /api/app/models")), \
                mock.patch.object(views, "choose", new=mock.AsyncMock(return_value=None)):
            chat.do_model("")
            await asyncio.gather(*chat._tasks)
        self.assertTrue(any(m == "GET" and p == "/api/app/models" for m, p, _ in host.calls))


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_host_api_and_unknown_rules_guard(self):
        host = FakeHost(
            app_settings={
                "values": {"general": {"flag": False}},
                "schema": {
                    "general": {
                        "flag": {"name": "general.flag", "title": {"en": "Flag"}, "about": {"en": "A flag"},
                                 "type": "bool", "default": False, "scope": "global", "shown": True},
                    }
                },
            },
            agent_settings={
                "values": {"custom.unknown_rules": []},
                "schema": {
                    "custom.unknown_rules": {"name": "custom.unknown_rules", "title": {"en": "Custom Rules"},
                                             "about": {"en": "Identity rules"}, "type": "rules",
                                             "scope": "identity", "shown": True},
                },
            },
        )
        client = life.Client(host, "main")
        store = mock.Mock()
        seen_rows = []
        read_calls = []

        async def choose(title, rows, **kw):
            seen_rows.append((title, list(rows)))
            if title == "Settings":
                call_idx = len([t for t, _ in seen_rows if t == "Settings"]) - 1
                if call_idx == 0:
                    return next(i for i, r in enumerate(rows) if "Flag" in r)
                if call_idx == 1:
                    return next(i for i, r in enumerate(rows) if "Custom Rules" in r)
                return None
            return None

        with mock.patch("harness.settings.Settings", return_value=store), \
                mock.patch.object(views, "choose", side_effect=choose), \
                mock.patch.object(views, "read", new=mock.AsyncMock(side_effect=lambda *a, **kw: read_calls.append(a))):
            changed = await tui_settings.config_view("unused", client)

        # Global setting went through /api/app/settings, never local disk store
        self.assertEqual(host.posted("/api/app/settings"), [{"general": {"flag": True}}])
        store.update.assert_not_called()
        # Unknown identity-only rules key did not raise KeyError
        self.assertTrue(any("Custom Rules" in str(a[0]) for a in read_calls))
        self.assertEqual(len(changed), 1)

    async def test_renaming_the_identity_open_here_shows_its_new_name_at_once(self):
        host = FakeHost()
        names = {"main": "Main"}
        real_get = host.get
        host.get = lambda path, timeout=None: [{"id": "main", "name": names["main"], "current": True}] \
            if path == "/api/agent/identities" else real_get(path, timeout)
        chat = make_agent_chat(host)
        chat._host = lambda *a, **kw: host
        chat._guarded = lambda function: function()

        async def renamed_then(result):
            names["main"] = "Pine"       # r in the view: the host has the new name
            return result

        for left_with, name in ((None, "Pine"), ({"id": "main", "name": "Pine"}, "Pine")):
            names["main"], chat.identity["name"] = "Main", "Main"
            with mock.patch.object(tui_settings, "identities_view", new=lambda *a, result=left_with: renamed_then(result)):
                chat.do_ghost("")
                await asyncio.gather(*chat._tasks)
            self.assertEqual(chat.identity["name"], name)
            self.assertIs(chat.conversation.identity, chat.identity)   # the same conversation, not a new one
            self.assertIn("Pine (main)", chat._identity_part())

    async def test_a_rename_from_elsewhere_is_the_name_in_status_and_in_the_list_of_conversations(self):
        host = FakeHost()
        real_get = host.get
        host.get = lambda path, timeout=None: [{"id": "main", "name": "Check1", "current": True}] \
            if path == "/api/agent/identities" else {"chats": [{"chat": "main", "title": "Main", "kind": "main"}]} \
            if path.startswith("/api/agent/chats") else real_get(path, timeout)
        chat = make_agent_chat(host)
        chat.identity["name"] = "Check0"       # as it was when the chat opened; another terminal renamed it since
        chat._host = lambda *a, **kw: host
        chat._guarded = lambda function: function()

        with mock.patch("harness.cli.host_lines", return_value=["host running", "  identities  main Check1 (1 places)"]), \
                mock.patch("harness.providers.load", side_effect=ValueError("skip")):
            lines = chat._status_lines()
        self.assertIn("  Identity      Check1 (main)", lines)
        self.assertIn("Check1 (main)", chat._identity_part())

        chat.identity["name"] = "Check0"
        titles = []

        async def choose(title, *a, **kw):
            titles.append(title)

        with mock.patch.object(views, "choose", new=choose):
            chat.do_sessions("")
            await asyncio.gather(*chat._tasks)
        self.assertEqual(titles, ["Conversations of Check1"])
        self.assertIs(chat.conversation.identity, chat.identity)   # the same conversation, with the one identity


if __name__ == "__main__":
    unittest.main()
