"""Tests for Cursor JSONL chat-history import and the shared transcript-provider registry."""

import argparse
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import helpers
from harness.cli import _session_commands
from harness.host import Host
from harness.host.server import HostServer
from harness.host.tasks import TaskHost
from harness.providers import TRANSCRIPT_PROVIDERS, transcript_provider_list
from harness.tui.commands import Commands

sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))
from harness_external_agents import host as ext_host
from harness_external_agents import observe


def _write_jsonl(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


class ProviderRegistryContractTests(unittest.TestCase):
    def test_ssot_providers_match_cli_and_gate(self):
        expected = tuple(TRANSCRIPT_PROVIDERS)
        self.assertIn("claude-code", expected)
        self.assertIn("codex", expected)
        self.assertIn("cursor", expected)

        parser = argparse.ArgumentParser()
        _session_commands(parser)
        import_action = next(
            action for action in parser._subparsers._group_actions
            if "import" in action.choices
        ).choices["import"]
        provider_arg = next(arg for arg in import_action._actions if arg.dest == "provider")
        self.assertEqual(tuple(provider_arg.choices), expected)

        with tempfile.TemporaryDirectory() as tmp:
            sample = _write_jsonl(Path(tmp).resolve() / "sample.jsonl", [])
            with self.assertRaisesRegex(ValueError, "cursor"):
                ext_host.import_session(Path(tmp).resolve() / "trace", "unknown-tool", str(sample), False)

    def test_desktop_data_page_uses_api_not_hardcoded_providers(self):
        data_js = (helpers.ROOT / "packages" / "app" / "ui" / "static" / "js" / "pages" / "data.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("/api/sessions/import", data_js)
        self.assertIn("data-import-history", data_js)
        self.assertNotIn("'claude-code'", data_js)
        self.assertNotIn("'codex'", data_js)
        self.assertNotIn("'cursor'", data_js)

    def test_tui_do_import_validates_against_ssot_registry(self):
        notes = []

        class StubChat(Commands):
            def __init__(self):
                self.generation = 1

            def note(self, text, style=None):
                notes.append((text, style))

        chat = StubChat()
        chat.do_import("unknown /tmp/a.jsonl")
        self.assertEqual(len(notes), 1)
        for provider_id in TRANSCRIPT_PROVIDERS:
            self.assertIn(provider_id, notes[0][0])

        notes.clear()
        chat.do_import("cursor")
        self.assertEqual(len(notes), 1)
        self.assertIn("cursor", notes[0][0])


class CursorObserveTests(unittest.TestCase):
    def test_nested_cursor_transcript_parsing_and_user_query_stripping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            uuid = "11111111-2222-3333-4444-555555555555"
            transcript = _write_jsonl(
                root / "empty-window" / "agent-transcripts" / uuid / f"{uuid}.jsonl",
                [
                    {
                        "role": "user",
                        "message": {
                            "content": [
                                {"type": "text", "text": "<user_query>\nExplain quicksort\n</user_query>"}
                            ]
                        },
                    },
                    {
                        "role": "assistant",
                        "message": {
                            "content": [
                                {"type": "text", "text": "Quicksort partitions around a pivot."},
                                {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
                            ]
                        },
                    },
                    {
                        "role": "assistant",
                        "message": {
                            "content": [
                                {"type": "tool_use", "id": "t2", "name": "run_cmd", "input": {}},
                            ]
                        },
                    },
                    {
                        "role": "user",
                        "message": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": "<timestamp>2026-12-03</timestamp>\n<user_query>\nAdd a test\n</user_query>",
                                }
                            ]
                        },
                    },
                    {
                        "role": "user",
                        "message": {
                            "content": [{"type": "text", "text": "<user_query>   </user_query>"}]
                        },
                    },
                    {
                        "role": "user",
                        "message": {
                            "content": [{"type": "text", "text": "Plain follow-up"}]
                        },
                    },
                ],
            )
            before_bytes = transcript.read_bytes()
            before_mtime = transcript.stat().st_mtime_ns

            external_id, cwd = observe.identity(transcript, "cursor")
            self.assertEqual(external_id, uuid)
            self.assertEqual(cwd, str(transcript.parent))

            parsed = [observe.message(item, "cursor") for item in observe.records(transcript)]
            parsed = [m for m in parsed if m is not None]
            self.assertEqual(
                parsed,
                [
                    ("user_message", "Explain quicksort"),
                    ("agent_message", "Quicksort partitions around a pivot."),
                    ("user_message", "Add a test"),
                    ("user_message", "Plain follow-up"),
                ],
            )
            self.assertEqual(transcript.read_bytes(), before_bytes)
            self.assertEqual(transcript.stat().st_mtime_ns, before_mtime)

    def test_flat_cursor_transcript_and_slug_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # Simulate a real project tree with dots, hyphens, and hidden dirs.
            project_dir = root / "Users" / "alice.5" / ".cache" / "my-project"
            project_dir.mkdir(parents=True)
            slug = "Users-alice-5-cache-my-project"
            resolved = observe._resolve_cursor_slug(slug, root=root)
            self.assertEqual(resolved, project_dir)

            uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
            flat = _write_jsonl(
                root / "cursor-projects" / slug / "agent-transcripts" / f"{uuid}.jsonl",
                [
                    {"role": "user", "message": {"content": [{"type": "text", "text": "<user_query>Hi</user_query>"}]}},
                    {"role": "assistant", "message": {"content": [{"type": "text", "text": "Hello!"}]}},
                ],
            )
            self.assertEqual(observe._cursor_cwd(flat, root=root), str(project_dir))
            external_id, _ = observe.identity(flat, "cursor")
            self.assertEqual(external_id, uuid)

    def test_invalid_cursor_transcript_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            bad = _write_jsonl(root / "not-cursor.jsonl", [{"hello": "world"}])
            with self.assertRaisesRegex(ValueError, "Cursor"):
                observe.identity(bad, "cursor")


class HostSessionImportIntegrationTests(unittest.TestCase):
    def _wait_for(self, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out waiting for imported session")
            time.sleep(0.01)

    def _run_server(self, directory: Path):
        app = object.__new__(TaskHost)
        app.directory = directory
        app.conversations_dir = directory / "conversations"
        app.conversations_dir.mkdir(parents=True, exist_ok=True)
        app.starting, app.focus_chat = {}, None
        app._external_start_lock = threading.Lock()
        server = HostServer(("127.0.0.1", 0), app, token="test-key")
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        return server, listener

    def test_host_imports_cursor_claude_and_codex_with_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            server_dir = root / "host-data"
            server_dir.mkdir()
            project_dir = root / "workspace"
            project_dir.mkdir()

            cursor_uuid = "99999999-8888-7777-6666-555555555555"
            cursor_file = _write_jsonl(
                root / "empty-window" / "agent-transcripts" / cursor_uuid / f"{cursor_uuid}.jsonl",
                [
                    {"role": "user", "message": {"content": [{"type": "text", "text": "<user_query>Cursor hi</user_query>"}]}},
                    {"role": "assistant", "message": {"content": [{"type": "text", "text": "Cursor reply"}]}},
                ],
            )
            claude_file = _write_jsonl(
                root / "claude.jsonl",
                [
                    {
                        "sessionId": "claude-1",
                        "cwd": str(project_dir),
                        "type": "user",
                        "message": {"content": [{"type": "text", "text": "Claude hi"}]},
                    },
                    {
                        "sessionId": "claude-1",
                        "cwd": str(project_dir),
                        "type": "assistant",
                        "message": {"content": [{"type": "text", "text": "Claude reply"}]},
                    },
                ],
            )
            codex_file = _write_jsonl(
                root / "codex.jsonl",
                [
                    {"type": "session_meta", "payload": {"id": "codex-1", "cwd": str(project_dir)}},
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": "Codex hi"}],
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "Codex reply"}],
                        },
                    },
                ],
            )

            module = SimpleNamespace(import_session=ext_host.import_session)
            with patch("harness.extensions.modules", return_value=[module]):
                server, listener = self._run_server(server_dir)
                try:
                    host = Host(f"http://127.0.0.1:{server.server_port}", "test-key")

                    # GET /api/sessions/import exposes SSOT providers
                    meta = host.get("/api/sessions/import")
                    self.assertTrue(meta["available"])
                    self.assertEqual(meta["providers"], transcript_provider_list())

                    # Cursor import + dedupe
                    first_res = host.post("/api/sessions/import", {"provider": "cursor", "file": str(cursor_file), "follow": False})
                    self.assertFalse(first_res["duplicate"])
                    conv = server.conversations[first_res["run"]]
                    self._wait_for(lambda: conv.status == "FINISHED")
                    events = (conv.directory / "events.jsonl").read_text(encoding="utf-8")
                    self.assertIn("Cursor hi", events)
                    self.assertIn("Cursor reply", events)
                    self.assertNotIn("<user_query>", events)

                    second_res = host.post("/api/sessions/import", {"provider": "cursor", "file": str(cursor_file), "follow": False})
                    self.assertTrue(second_res["duplicate"])
                    self.assertEqual(second_res["run"], first_res["run"])
                    self.assertEqual(second_res["id"], first_res["id"])

                    # Claude Code still works + dedupes
                    claude_res = host.post("/api/sessions/import", {"provider": "claude-code", "file": str(claude_file), "follow": False})
                    self.assertFalse(claude_res["duplicate"])
                    claude_conv = server.conversations[claude_res["run"]]
                    self._wait_for(lambda: claude_conv.status == "FINISHED")
                    self.assertIn("Claude reply", (claude_conv.directory / "events.jsonl").read_text(encoding="utf-8"))
                    claude_dup = host.post("/api/sessions/import", {"provider": "claude-code", "file": str(claude_file), "follow": False})
                    self.assertTrue(claude_dup["duplicate"])

                    # Codex still works + dedupes
                    codex_res = host.post("/api/sessions/import", {"provider": "codex", "file": str(codex_file), "follow": False})
                    self.assertFalse(codex_res["duplicate"])
                    codex_conv = server.conversations[codex_res["run"]]
                    self._wait_for(lambda: codex_conv.status == "FINISHED")
                    self.assertIn("Codex reply", (codex_conv.directory / "events.jsonl").read_text(encoding="utf-8"))
                    codex_dup = host.post("/api/sessions/import", {"provider": "codex", "file": str(codex_file), "follow": False})
                    self.assertTrue(codex_dup["duplicate"])
                finally:
                    for conv in server.conversations.values():
                        conv.close()
                    server.shutdown()
                    server.server_close()
                    listener.join(5)


if __name__ == "__main__":
    unittest.main()
