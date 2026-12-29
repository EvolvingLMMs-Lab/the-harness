"""Wave 3 TUI regression tests: worktrees, SSH places & /diff, artifact turn footer & approval,
ACP model_options, Host API consolidation, settings.py, library.py, and Windows-safe pty.py."""

import asyncio
import importlib
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401
from harness.problems import Problem
from harness.tui import agent as life, library, pty as tui_pty, settings as tui_settings, views
from harness.tui.chat import Chat


class FakeHost:
    def __init__(self, *, places=None, chats=None, worktree_list=None, worktree_status=None,
                 ssh_hosts=None, place_changes=None, artifacts=None, artifact=None,
                 models=None, app_settings=None, agent_settings=None, rules=None):
        self.places = list(places or [])
        self.chats = list(chats or [{"chat": "main", "kind": "main", "title": "Main conversation"}])
        self.worktree_list_data = worktree_list or {"git": False, "branches": [], "worktrees": []}
        self.worktree_status_data = worktree_status or {"is_worktree": False}
        self.ssh_hosts_data = ssh_hosts if ssh_hosts is not None else []
        self.place_changes_data = place_changes
        self.artifacts_data = list(artifacts or [])
        self.artifact_data = dict(artifact or {})
        self.models_data = list(models or [])
        self.app_settings_data = app_settings or {"values": {}, "schema": {}}
        self.agent_settings_data = agent_settings or {"values": {}, "schema": {}, "spaces": {}}
        self.rules_data = rules or {"files": []}
        self.calls = []
        self.new_chat_counter = 0

    def get(self, path, timeout=None):
        parts = urlsplit(path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append(("GET", parts.path, query))
        if parts.path == "/api/agent/places":
            return {"places": list(self.places)}
        if parts.path == "/api/agent/chats":
            return {"chats": list(self.chats)}
        if parts.path == "/api/agent/worktree":
            if query.get("action") == "list":
                return dict(self.worktree_list_data)
            return dict(self.worktree_status_data)
        if parts.path == "/api/app/ssh_hosts":
            return {"hosts": list(self.ssh_hosts_data)}
        if parts.path == "/api/app/place_changes":
            if isinstance(self.place_changes_data, Exception):
                raise self.place_changes_data
            return self.place_changes_data
        if parts.path == "/api/app/artifacts":
            return {"artifacts": list(self.artifacts_data)}
        if parts.path == "/api/app/artifact":
            return dict(self.artifact_data)
        if parts.path == "/api/app/models":
            return {"models": list(self.models_data)}
        if parts.path == "/api/app/settings":
            return dict(self.app_settings_data)
        if parts.path == "/api/agent/settings":
            return dict(self.agent_settings_data)
        if parts.path == "/api/app/rules":
            return dict(self.rules_data)
        if parts.path == "/api/agent/life":
            return {"busy": [], "spent_today": 0.0, "budget": 5.0}
        return {}

    def post(self, path, body=None, timeout=None):
        body = dict(body or {})
        self.calls.append(("POST", path, body))
        if path == "/api/agent/places":
            if body.get("action") == "ssh":
                return {"place": f"ssh-{body.get('host')}", "places": list(self.places)}
            return {"place": "proj", "places": list(self.places)}
        if path == "/api/agent/new_chat":
            self.new_chat_counter += 1
            return {"chat": f"chat-{self.new_chat_counter}"}
        if path == "/api/agent/chats":
            return {"chats": list(self.chats)}
        if path == "/api/agent/worktree":
            if body.get("action") == "merge":
                return {"merged": True, "branch": "harness/chat-1", "base_branch": "main", "ahead": 2}
            if body.get("action") == "discard":
                return {"discarded": True, "branch": "harness/chat-1"}
        if path == "/api/agent/say":
            return {"queued": "q1"}
        if path == "/api/app/settings":
            for sec, vals in body.items():
                if isinstance(vals, dict):
                    self.app_settings_data.setdefault("values", {}).setdefault(sec, {}).update(vals)
            return {"values": self.app_settings_data.get("values", {})}
        if path == "/api/agent/settings":
            key = body.get("key")
            if key and key.startswith("spaces.") and key.endswith(".proactive"):
                place = key.removeprefix("spaces.").removesuffix(".proactive")
                self.agent_settings_data.setdefault("spaces", {})[place] = body.get("value")
            elif key:
                self.agent_settings_data.setdefault("values", {})[key] = body.get("value")
            return dict(self.agent_settings_data)
        return {}

    def posted(self, path):
        return [body for method, p, body in self.calls if method == "POST" and p == path]


def make_agent_chat(host, *, chat_id="chat-1", mode="auto", model=None, model_options=None):
    chat = Chat.__new__(Chat)
    chat.host = host
    chat.identity = {"id": "main", "name": "Main"}
    conv = life.AgentChat(host, chat.identity, chat_id, "Chat 1")
    conv.mode = mode
    conv.model = model
    conv.model_options = model_options
    chat.conversation = conv
    chat.generation = 1
    chat.waiting = None
    chat.status = "IDLE"
    chat.exec_mode = mode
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
    chat.switched = []
    chat.sent = []
    chat.pending_artifacts = {}
    chat.echoed = []
    chat.queue = {"held": False, "running": None, "queued": []}
    chat.ask = None
    chat.context = None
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
    chat._switch = lambda h, cid, title: chat.switched.append((cid, title))
    chat._background = lambda fn, *a, **kw: fn(*a, **kw)
    chat._refresh_next_model = lambda **kw: True
    chat._read_settings = lambda: None
    chat._load_skills = lambda *a, **kw: None
    chat._give_back = lambda: None
    chat.send = lambda text, *a, **kw: chat.sent.append(text)

    async def fake_view(coro):
        return await coro

    chat._view = fake_view
    return chat


class WorktreeAndMergeTests(unittest.IsolatedAsyncioTestCase):
    async def test_project_worktree_picks_base_branch_or_existing_worktree(self):
        host = FakeHost(
            places=[{"id": "repo", "kind": "folder", "title": "repo", "folder": "/tmp/repo", "git": True}],
            chats=[{"chat": "chat-1", "kind": "new", "workspace_locked": False}],
            worktree_list={
                "git": True,
                "current_branch": "main",
                "branches": ["main", "feat/x"],
                "worktrees": [
                    {"path": "/tmp/repo", "name": "repo", "branch": "main", "main": True},
                    {"path": "/tmp/repo-wt2", "name": "repo-wt2", "branch": "harness/old", "main": False},
                ],
            },
        )
        chat = make_agent_chat(host)

        # Pick isolated copy (index 2: 0=It decides, 1=repo, 2=repo isolated copy), then base branch feat/x (index 1)
        picks = iter([2, 1])
        with mock.patch.object(views, "choose", new=mock.AsyncMock(side_effect=lambda *a, **kw: next(picks))):
            chat.do_project("")
            await asyncio.gather(*chat._tasks)
        chat_posts = host.posted("/api/agent/chats")
        self.assertEqual(chat_posts[-1]["place"], "repo")
        self.assertEqual(chat_posts[-1]["isolation"], "worktree")
        self.assertEqual(chat_posts[-1]["base_branch"], "feat/x")
        self.assertNotIn("worktree_path", chat_posts[-1])

        # Now pick existing worktree (index 2 in worktree picker) on a locked chat -> new_chat with worktree_path
        host.chats = [{"chat": "chat-1", "kind": "new", "workspace_locked": True}]
        chat._tasks.clear()
        picks2 = iter([2, 2])
        with mock.patch.object(views, "choose", new=mock.AsyncMock(side_effect=lambda *a, **kw: next(picks2))):
            chat.do_project("")
            await asyncio.gather(*chat._tasks)
        new_posts = host.posted("/api/agent/new_chat")
        self.assertEqual(new_posts[-1]["place"], "repo")
        self.assertEqual(new_posts[-1]["isolation"], "worktree")
        self.assertEqual(new_posts[-1]["worktree_path"], "/tmp/repo-wt2")

    async def test_agent_chat_merge_status_merge_and_discard(self):
        host = FakeHost(
            worktree_status={
                "is_worktree": True,
                "branch": "harness/chat-1",
                "base_branch": "main",
                "ahead": 2,
                "dirty": 0,
                "managed": True,
            }
        )
        chat = make_agent_chat(host)

        # /merge status
        chat.do_merge("status")
        await asyncio.gather(*chat._tasks)
        self.assertTrue(any("harness/chat-1 → main" in t and "2 ahead" in t for t, _ in chat.notes))

        # /merge interactive -> pick merge (0)
        chat._tasks.clear()
        with mock.patch.object(views, "choose", new=mock.AsyncMock(return_value=0)):
            chat.do_merge("")
            await asyncio.gather(*chat._tasks)
        self.assertEqual(host.posted("/api/agent/worktree")[-1]["action"], "merge")
        self.assertTrue(any("Merged harness/chat-1 into main" in t for t, _ in chat.notes))

        # /merge discard -> confirm -> discard
        chat._tasks.clear()
        with mock.patch.object(views, "confirm", new=mock.AsyncMock(return_value=True)):
            chat.do_merge("discard")
            await asyncio.gather(*chat._tasks)
        self.assertEqual(host.posted("/api/agent/worktree")[-1]["action"], "discard")
        self.assertTrue(any("Discarded worktree harness/chat-1" in t for t, _ in chat.notes))


class SshDiffAndPtyTests(unittest.IsolatedAsyncioTestCase):
    async def test_project_lists_ssh_places_and_connects_new_ssh_host(self):
        host = FakeHost(
            places=[
                {"id": "gpu-box", "kind": "ssh", "title": "work @ dev", "target": "dev", "host": "dev", "folder": "~/work"},
            ],
            chats=[{"chat": "chat-1", "kind": "new", "workspace_locked": False}],
            ssh_hosts=[{"host": "prod-box", "hostname": "10.0.0.5", "user": "alice", "port": 2222}],
        )
        chat = make_agent_chat(host)
        seen_rows = []

        async def choose_existing(title, rows, **kw):
            seen_rows.append((title, list(rows)))
            return 1  # existing SSH place gpu-box

        with mock.patch.object(views, "choose", side_effect=choose_existing):
            chat.do_project("")
            await asyncio.gather(*chat._tasks)
        self.assertTrue(any("ssh://dev:~/work" in r for r in seen_rows[0][1]))
        self.assertTrue(any("Connect SSH host…" in r for r in seen_rows[0][1]))
        self.assertEqual(host.posted("/api/agent/chats")[-1]["place"], "gpu-box")

        # Now pick "Connect SSH host…" -> pick prod-box -> enter /srv/app
        chat._tasks.clear()
        seen_rows.clear()

        async def choose_connect(title, rows, **kw):
            seen_rows.append((title, list(rows)))
            if title == "Where this chat works":
                return rows.index("Connect SSH host…")
            return 0  # prod-box

        with mock.patch.object(views, "choose", side_effect=choose_connect), \
                mock.patch.object(views, "ask", new=mock.AsyncMock(return_value="/srv/app")):
            chat.do_project("")
            await asyncio.gather(*chat._tasks)
        ssh_post = host.posted("/api/agent/places")[-1]
        self.assertEqual(ssh_post, {"identity": "main", "action": "ssh", "host": "prod-box",
                                    "folder": "/srv/app", "user": "alice", "port": 2222})
        self.assertEqual(host.posted("/api/agent/chats")[-1]["place"], "ssh-prod-box")

    def test_diff_reports_backend_error_and_does_not_truncate_at_80_lines(self):
        # Backend error must not falsely claim "No project folder attached"
        host_err = FakeHost(place_changes={"error": "ssh authentication failed", "ssh": True})
        chat_err = make_agent_chat(host_err)
        chat_err.do_diff("")
        self.assertTrue(any("ssh authentication failed" in t for t, _ in chat_err.notes))
        self.assertFalse(any("No project folder attached" in t for t, _ in chat_err.notes))

        # 120-line diff must render all lines without silent [:80] truncation
        long_diff = "\n".join(f"+line {i}" for i in range(1, 121))
        host_ok = FakeHost(place_changes={
            "folder": "remote-repo",
            "branch": "main",
            "ssh": True,
            "files": [{"path": "big.py", "status": "M", "added": 120, "removed": 0, "diff": long_diff}],
        })
        chat_ok = make_agent_chat(host_ok)
        chat_ok.do_diff("")
        rendered = "\n".join(str(item) for item in chat_ok.printed)
        self.assertIn("+line 1", rendered)
        self.assertIn("+line 120", rendered)

        # VS Code-aligned git status badges: ?? -> U, UU -> !, R -> R
        host_badges = FakeHost(place_changes={
            "folder": "repo",
            "branch": "main",
            "files": [
                {"path": "new.txt", "status": "??", "added": 2, "removed": 0, "diff": "+a\n+b"},
                {"path": "conf.py", "status": "UU", "added": 1, "removed": 1, "diff": "-x\n+y"},
                {"path": "moved.py", "status": "RM", "added": 0, "removed": 0, "diff": ""},
            ],
        })
        chat_badges = make_agent_chat(host_badges)
        chat_badges.do_diff("")
        badge_out = "\n".join(str(item) for item in chat_badges.printed)
        self.assertIn("  U new.txt +2 -0", badge_out)
        self.assertIn("  ! conf.py +1 -1", badge_out)
        self.assertIn("  R moved.py +0 -0", badge_out)
        self.assertNotIn("??", badge_out)

    def test_pty_import_safe_and_raises_problem_without_posix_termios(self):
        reloaded = importlib.reload(tui_pty)
        with mock.patch.object(reloaded, "termios", None), mock.patch.object(reloaded, "tty", None):
            with self.assertRaises(Problem) as ctx:
                reloaded.attach(SimpleNamespace(), SimpleNamespace())
            self.assertEqual(ctx.exception.code, "pty_unavailable")


class ArtifactTurnFooterAndApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_artifacts_buffered_deduplicated_and_flushed_after_reply(self):
        host = FakeHost()
        chat = make_agent_chat(host)

        # Two revisions of same artifact emitted before reply -> buffered, not printed yet
        chat._agent_show({"event": "artifact", "name": "plan.md", "title": "Plan v1", "summary": "draft", "request_approval": False})
        chat._agent_show({"event": "artifact", "name": "plan.md", "title": "Plan v2", "summary": "final", "request_approval": True})
        self.assertEqual(chat.printed, [])

        # Reply arrives -> reply printed first, then deduplicated v2 artifact footer after reply
        chat._agent_show({"event": "reply", "text": "Here is the plan."})
        rendered = [str(item) if not hasattr(item, "markdown") else getattr(item, "markdown", "") for item in chat.printed]
        joined = "\n".join(rendered)
        self.assertNotIn("Plan v1", joined)
        self.assertIn("Plan v2 (plan.md) · awaiting approval", joined)
        # Artifact line must appear AFTER the reply
        answer_idx = next(i for i, x in enumerate(chat.printed) if type(x).__name__ == "Answer")
        art_idx = next(i for i, x in enumerate(chat.printed) if "Plan v2" in str(x))
        self.assertGreater(art_idx, answer_idx)

        # Artifact emitted without reply -> flushed at turn end (done)
        chat.printed.clear()
        chat._agent_show({"event": "artifact", "name": "notes.md", "title": "Notes", "request_approval": False})
        self.assertEqual(chat.printed, [])
        chat._agent_show({"event": "done", "note": ""})
        self.assertTrue(any("Notes (notes.md)" in str(x) for x in chat.printed))

    async def test_do_artifacts_approve_and_proceed_switches_plan_to_auto_and_sends(self):
        host = FakeHost(
            artifacts=[{"name": "implementation_plan.md", "title": "Plan", "request_approval": True}],
            artifact={"name": "implementation_plan.md", "text": "# Plan\nDo it", "request_approval": True},
        )
        chat = make_agent_chat(host, mode="plan")
        with mock.patch.object(views, "choose", new=mock.AsyncMock(side_effect=[0, 0])), \
                mock.patch.object(views, "read", new=mock.AsyncMock(return_value=None)):
            chat.do_artifacts("")
            await asyncio.gather(*chat._tasks)
        mode_posts = [b for b in host.posted("/api/agent/chats") if b.get("action") == "mode"]
        self.assertEqual(mode_posts[-1]["mode"], "auto")
        self.assertEqual(chat.exec_mode, "auto")
        self.assertEqual(chat.conversation.mode, "auto")
        self.assertEqual(chat.sent, ["Approved implementation_plan.md. Please proceed with implementation."])


    async def test_artifact_approval_from_seen_records_and_cleared_after_user_reply(self):
        host = FakeHost(
            artifacts=[{"name": "plan.md", "title": "Plan"}],
            artifact={"name": "plan.md", "text": "# Plan"},
        )
        chat = make_agent_chat(host, mode="plan")
        chat.seen = [{"event": "artifact", "name": "plan.md", "request_approval": True}]
        self.assertTrue(chat._artifact_awaiting_approval("plan.md"))
        # Subsequent user message clears awaiting_approval
        chat.seen.append({"event": "user", "text": "Approved"})
        self.assertFalse(chat._artifact_awaiting_approval("plan.md"))

        # Flushing buffered artifact before next user message drops awaiting approval marker
        chat._agent_show({"event": "artifact", "name": "plan.md", "title": "Plan", "request_approval": True})
        chat._agent_show({"event": "user", "text": "moving on"})
        joined = "\n".join(str(x) for x in chat.printed)
        self.assertIn("Plan (plan.md)", joined)
        self.assertNotIn("awaiting approval", joined)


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


class SettingsAndLibraryTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_host_api_unknown_rules_guard_and_spaces_proactive(self):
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
                "spaces": {"repo-1": "learn"},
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
                    return next(i for i, r in enumerate(rows) if "repo-1 · proactive" in r)
                if call_idx == 2:
                    return next(i for i, r in enumerate(rows) if "Custom Rules" in r)
                return None
            if title == "repo-1 · proactive":
                return 2  # "do" ("Act")
            return None

        with mock.patch("harness.settings.Settings", return_value=store), \
                mock.patch.object(views, "choose", side_effect=choose), \
                mock.patch.object(views, "read", new=mock.AsyncMock(side_effect=lambda *a, **kw: read_calls.append(a))):
            changed = await tui_settings.config_view("unused", client)

        # Global setting went through /api/app/settings, never local disk store
        self.assertEqual(host.posted("/api/app/settings"), [{"general": {"flag": True}}])
        store.update.assert_not_called()
        # Space proactive setting went through /api/agent/settings
        self.assertEqual(host.posted("/api/agent/settings"), [{"identity": "main", "key": "spaces.repo-1.proactive", "value": "do"}])
        # Unknown identity-only rules key did not raise KeyError
        self.assertTrue(any("Custom Rules" in str(a[0]) for a in read_calls))
        self.assertEqual(len(changed), 2)

    async def test_library_core_protection_skills_sources_and_rules_entry(self):
        # Empty skills message points to /skills sources (not /mcp) and overview includes Rules
        rows, headers, items = library.listing(
            {"skills": [], "memory": {}},
            {"nodes": []},
            rules=[{"scope": "global", "name": "AGENTS.md", "exists": True}],
        )
        joined = "\n".join(rows)
        self.assertIn("/skills sources", joined)
        self.assertNotIn("/mcp", joined)
        self.assertIn("rules", [rows[i] for i in headers])
        self.assertIn(("rules",), items)

        # Core nodes display [core], allow owner disable/enable (x) like App/reactions.py, and disallow remove (u)
        core_node = {"name": "safety_root", "about": "Safety root", "core": True, "source": "builtin", "enabled": True, "children": 0}
        tree_text = library.tree_rows({"nodes": [core_node]})
        self.assertIn("[core]", tree_text[0])

        host = FakeHost()
        client = life.Client(host, "main")
        read_msgs = []
        posted_tree = []
        actions = iter([("x", 0), ("u", 0), None])
        with mock.patch.object(client, "get", return_value={"nodes": [core_node]}), \
                mock.patch.object(client, "post", side_effect=lambda ep, body: posted_tree.append((ep, body))), \
                mock.patch.object(views, "browse", new=mock.AsyncMock(side_effect=lambda *a, **kw: next(actions))), \
                mock.patch.object(views, "read", new=mock.AsyncMock(side_effect=lambda *a, **kw: read_msgs.append(a))):
            await library.tree_view(client)
        self.assertEqual(posted_tree, [("tree", {"action": "disable", "name": "safety_root"})])
        self.assertTrue(any("cannot be removed" in str(m[1]) for m in read_msgs))

        # library_view opening Rules item calls /api/app/rules and reads chosen rule
        host_rules = FakeHost(rules={
            "files": [
                {"scope": "global", "name": "AGENTS.md", "path": "~/.harness/AGENTS.md", "exists": True, "text": "global text"},
                {"scope": "memory", "name": "note.md", "path": "x", "exists": True, "text": "skip"},
            ]
        })
        client_rules = life.Client(host_rules, "main")
        opened_rule = []
        browse_seq = iter([("enter", 8), None])  # select the rules row (found dynamically below)
        async def fake_browse(title, rows, **kw):
            idx = next((i for i, r in enumerate(rows) if r.startswith("▸ rules")), 0)
            action = next(browse_seq)
            return ("enter", idx) if action is not None else None

        with mock.patch.object(client_rules, "get", side_effect=lambda name, **kw: {"skills": [], "memory": {}} if name == "learned" else {"nodes": []}), \
                mock.patch.object(views, "browse", side_effect=fake_browse), \
                mock.patch.object(views, "choose", new=mock.AsyncMock(return_value=0)), \
                mock.patch.object(views, "read", new=mock.AsyncMock(side_effect=lambda *a, **kw: opened_rule.append(a))):
            await library.library_view(client_rules, lambda *a: None)
        self.assertEqual(opened_rule, [("global/AGENTS.md", "global text")])


if __name__ == "__main__":
    unittest.main()
