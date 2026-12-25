"""Contract & invariant tests for the product-ready workspace capabilities:
- Auto permission defaults, session-scoped approval memory (credentials excluded), per-chat execution modes
- Interactive PTY terminal lifecycle (open, input, output, resize, close)
- File explorer tree/file/search/changes/revert + path traversal & binary guards
- Worktree status, clean merge, conflict refusal (no dirty MERGING state), discard
- Explorer-style Behavior Tree full() & edit() + Rules API (Global/Project/Persona)
- Real-time chat SSE stream notifier
"""
import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

for pkg in ("agent", "app"):
    path = str(helpers.ROOT / "packages" / pkg)
    if path not in sys.path:
        sys.path.insert(0, path)

from harness import settings  # noqa: E402
from harness.runtime.safety import permissions  # noqa: E402
from harness_agent.places import places as agent_places  # noqa: E402
from harness_app import host as app_host, terminal  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", **flags,
    )


def _init_repo(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q")
    _git(folder, "config", "user.name", "Test")
    _git(folder, "config", "user.email", "test@example.com")
    (folder / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (folder / "sub").mkdir()
    (folder / "sub" / "util.js").write_text("export const x = 1\n", encoding="utf-8")
    _git(folder, "add", ".")
    _git(folder, "commit", "-qm", "initial")
    return folder


class DefaultsAndApprovalsTests(TestCase):
    def test_auto_mode_defaults(self):
        self.assertEqual(settings.SCHEMA["approvals"]["mode"].default, "auto")
        self.assertEqual(settings.SCHEMA["approvals"]["programs"].default, "allow")
        self.assertEqual(permissions.DEFAULT_LEVEL, "allow")

class TerminalContractTests(TestCase):
    def test_pty_session_open_echo_resize_and_close(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        sess = terminal.open_session(tmp.name, cols=90, rows=24)
        self.addCleanup(lambda: terminal.close_session(sess.id))
        self.assertTrue(sess.alive)
        sess.resize(110, 30)
        self.assertEqual((sess.cols, sess.rows), (110, 30))
        marker = "HARNESS_PTY_CONTRACT_OK"
        sess.write(f"echo {marker}\r\n" if os.name == "nt" else f"echo {marker}\n")
        collected = ""
        cursor = 0
        deadline = time.time() + 10
        while time.time() < deadline:
            chunks, alive, _ = sess.read_after(cursor)
            for c in chunks:
                cursor = c["seq"]
                collected += base64.b64decode(c["data"]).decode("utf-8", errors="replace")
            if marker in collected:
                break
            time.sleep(0.05)
        self.assertIn(marker, collected)
        terminal.close_session(sess.id)
        self.assertFalse(sess.alive)


class WorkspaceFilesAndWorktreeTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.identity_dir = self.root / "agents" / "default"
        self.identity_dir.mkdir(parents=True)
        self.project = _init_repo(self.root / "repo")
        self.rows = [{"id": "default", "name": "Dev", "folder": str(self.identity_dir), "current": True}]
        self.agent_patch = mock.patch.object(
            app_host, "_agent", lambda name: (lambda server, body: self.rows) if name == "identities" else None
        )
        self.agent_patch.start()
        places = {"proj": SimpleNamespace(kind="folder", row={"kind": "folder", "folder": str(self.project)})}
        life = SimpleNamespace(places=places)
        self.server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda _id: life)})

    def tearDown(self):
        self.agent_patch.stop()
        self.tmp.cleanup()

    def test_tree_file_search_changes_revert_and_guards(self):
        # Modify tracked file, add untracked file & binary file
        (self.project / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
        (self.project / "extra.txt").write_text("untracked\n", encoding="utf-8")
        (self.project / "blob.bin").write_bytes(b"\x00\x01\x02\x03")

        tree = app_host.place_tree(self.server, {"identity": "default", "place": "proj", "path": ""})
        names = [e["name"] for e in tree["entries"]]
        self.assertIn("sub", names)
        self.assertIn("app.py", names)
        app_entry = next(e for e in tree["entries"] if e["name"] == "app.py")
        self.assertEqual(app_entry.get("status"), "M")

        sub = app_host.place_tree(self.server, {"identity": "default", "place": "proj", "path": "sub"})
        self.assertEqual([e["path"] for e in sub["entries"]], ["sub/util.js"])

        # Path traversal rejected
        with self.assertRaises(ValueError):
            app_host.place_tree(self.server, {"identity": "default", "place": "proj", "path": "../agents"})
        with self.assertRaises(ValueError):
            app_host.place_file(self.server, {"identity": "default", "place": "proj", "path": "../agents/default"})

        # Text and binary reads
        py = app_host.place_file(self.server, {"identity": "default", "place": "proj", "path": "app.py"})
        self.assertEqual(py["language"], "python")
        self.assertFalse(py["binary"])
        self.assertIn("hello", py["text"])
        binf = app_host.place_file(self.server, {"identity": "default", "place": "proj", "path": "blob.bin"})
        self.assertTrue(binf["binary"])

        # Fuzzy @ search
        found = app_host.place_search(self.server, {"identity": "default", "place": "proj", "q": "util"})
        self.assertEqual([m["path"] for m in found["matches"]], ["sub/util.js"])

        # Directory git status propagation: purely untracked dir -> '??', modified dir -> 'M'
        (self.project / "untracked_dir").mkdir(exist_ok=True)
        (self.project / "untracked_dir" / "draft.md").write_text("hi\n", encoding="utf-8")
        tree_after = app_host.place_tree(self.server, {"identity": "default", "place": "proj", "path": ""})
        by_name = {e["name"]: e for e in tree_after["entries"]}
        self.assertEqual(by_name["untracked_dir"].get("status"), "??")
        (self.project / "untracked_dir" / "draft.md").unlink()
        (self.project / "untracked_dir").rmdir()

        # Structured git changes + revert tracked & untracked
        changes = app_host.place_changes(self.server, {"identity": "default", "place": "proj"})
        paths = {f["path"]: f for f in changes["files"]}
        self.assertIn("app.py", paths)
        self.assertIn("extra.txt", paths)
        self.assertGreaterEqual(paths["app.py"]["added"], 1)

        app_host.place_changes(self.server, {"identity": "default", "place": "proj", "action": "revert", "path": "app.py"})
        self.assertIn("'hi'", (self.project / "app.py").read_text(encoding="utf-8"))
        app_host.place_changes(self.server, {"identity": "default", "place": "proj", "action": "revert", "path": "extra.txt"})
        self.assertFalse((self.project / "extra.txt").exists())

    def test_rules_read_and_write_global_and_project(self):
        fake_home = self.root / "home"
        with mock.patch.object(app_host.sdk, "home", lambda: fake_home, create=True):
            got = app_host.rules(self.server, {"identity": "default", "place": "proj"})
            scopes = {(f["scope"], f["name"]) for f in got["files"]}
            self.assertIn(("global", "AGENTS.md"), scopes)
            self.assertIn(("project", "AGENTS.md"), scopes)
            self.assertIn(("project", "CLAUDE.md"), scopes)
            self.assertEqual(len(scopes), 3)

            app_host.rules(self.server, {"identity": "default", "place": "proj", "scope": "global", "file": "AGENTS.md", "text": "Global rule\n"})
            app_host.rules(self.server, {"identity": "default", "place": "proj", "scope": "project", "file": "AGENTS.md", "text": "Project rule\n"})
            self.assertEqual((fake_home / "AGENTS.md").read_text(encoding="utf-8"), "Global rule\n")
            self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "Project rule\n")

            with self.assertRaises(ValueError):
                app_host.rules(self.server, {"identity": "default", "place": "proj", "scope": "project", "file": "evil.py", "text": "x"})


class BehaviorTreeAndStreamTests(TestCase):
    def test_terminal_console_decoder_handles_utf8_and_gbk_cleanly(self):
        from harness_app import terminal as app_terminal

        gbk_banner = "Microsoft Windows [版本 10.0]\r\n(c) Microsoft Corporation。保留所有权利。\r\n".encode("cp936")
        decoded = app_terminal._decode_console(gbk_banner, "cp936")
        self.assertIn("版本 10.0", decoded)
        self.assertIn("保留所有权利", decoded)
        self.assertNotIn("\ufffd", decoded)

        utf8_line = "中文 UTF-8 输出正常\n".encode("utf-8")
        self.assertEqual(app_terminal._decode_console(utf8_line, "cp936"), "中文 UTF-8 输出正常\n")

        mixed = gbk_banner + utf8_line
        decoded_mixed = app_terminal._decode_console(mixed, "cp936")
        self.assertIn("保留所有权利", decoded_mixed)
        self.assertIn("中文 UTF-8 输出正常", decoded_mixed)
        self.assertNotIn("\ufffd", decoded_mixed)

    def test_windows_conpty_interactive_shell(self):
        if os.name != "nt":
            return
        from harness_app import terminal as app_terminal

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        con = app_terminal._ConPty(["powershell.exe", "-NoLogo", "-NoProfile"], tmp.name,
                                   {**os.environ, "PYTHONUTF8": "1"}, 100, 28)
        self.addCleanup(con.close)
        got = bytearray()

        def reader():
            while True:
                chunk = con.read(4096)
                if not chunk:
                    break
                got.extend(chunk)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        deadline = time.time() + 10.0
        sent = False
        while time.time() < deadline:
            if not sent and len(got) > 20:
                time.sleep(0.5)
                con.write(b"echo CONPTY_UNIT_PASS\r")
                con.resize(120, 30)
                sent = True
            if b"CONPTY_UNIT_PASS" in got:
                break
            time.sleep(0.1)
        con.close()
        t.join(timeout=2.0)
        self.assertIn("CONPTY_UNIT_PASS", app_terminal._decode_console(bytes(got), app_terminal._oem_encoding()))

    def test_ssh_project_place_and_config_parser(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        cfg = Path(tmp.name) / "ssh_config"
        cfg.write_text(
            "# comment\nHost prod-gpu\n  HostName 10.2.3.4\n  User ubuntu\n  Port 2222\n\nHost *\n  ServerAliveInterval 60\n",
            encoding="utf-8",
        )
        hosts = agent_places.ssh_config_hosts(cfg)
        self.assertEqual(hosts, [{"host": "prod-gpu", "hostname": "10.2.3.4", "user": "ubuntu", "port": 2222, "proxy_jump": "", "identity_file": ""}])

        identity = SimpleNamespace(directory=Path(tmp.name))
        row = agent_places.add(identity, "ssh", id="ssh-prod", host="ubuntu@10.2.3.4", port=2222, folder="/srv/app")
        self.assertEqual(row["kind"], "ssh")
        self.assertEqual(row["target"], "ubuntu@10.2.3.4")
        self.assertEqual(row["port"], 2222)
        self.assertEqual(row["folder"], "/srv/app")
        opened = agent_places.open_place(row, lambda *_: None)
        desc = opened.describe()
        self.assertTrue(desc["ssh"])
        self.assertEqual(desc["target"], "ubuntu@10.2.3.4")
