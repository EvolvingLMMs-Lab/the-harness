"""What a restricted run hides (`isolation.hidden_roots`, also without `os.getuid`), that the sandbox is only on Linux, the file guard of the
kernel, and which MCP servers of an agent are recognized as the bridge of the host."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.execution import kernel as kernel_mod
from harness.runtime.safety import approval as approval_ssot
from harness.runtime.safety import isolation as isolation_mod


class WindowsIsolationTests(unittest.TestCase):
    def test_hidden_roots_as_root_hides_only_home_and_extra(self):
        # Root owns /usr as well, which holds the interpreter and the sandbox's own mount.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            extra_dir = Path(tmp) / "extra-hidden"
            extra_dir.mkdir()
            interpreter_prefix = Path(sys.executable).resolve().parents[1]
            with mock.patch.object(isolation_mod.os, "getuid", return_value=0, create=True), \
                 mock.patch.object(isolation_mod.Path, "home", return_value=home):
                roots = isolation_mod.hidden_roots([interpreter_prefix, Path(tmp)], extra=[extra_dir])
            self.assertEqual(roots, sorted({home.resolve(), extra_dir.resolve()}))

    def test_hidden_roots_leave_out_home_at_the_filesystem_root(self):
        # HOME=/ in some containers: a tmpfs on / hides nothing, and / would take the place of extra.
        with tempfile.TemporaryDirectory() as tmp:
            extra_dir = Path(tmp) / "extra-hidden"
            extra_dir.mkdir()
            filesystem_root = Path(Path(tmp).resolve().anchor)
            for uid in (0, 1000):
                with self.subTest(uid=uid), \
                     mock.patch.object(isolation_mod.os, "getuid", return_value=uid, create=True), \
                     mock.patch.object(isolation_mod.Path, "home", return_value=filesystem_root):
                    self.assertEqual(isolation_mod.hidden_roots([], extra=[extra_dir]), [extra_dir.resolve()])

    def test_hidden_roots_without_os_getuid_preserves_home_and_extra(self):
        with tempfile.TemporaryDirectory() as tmp:
            extra_dir = Path(tmp) / "extra-hidden"
            extra_dir.mkdir()
            sample_path = Path(tmp) / "some-project"
            sample_path.mkdir()

            orig_getuid = getattr(os, "getuid", None)
            if orig_getuid is not None:
                # On POSIX, simulate Windows where `os.getuid` does not exist.
                with mock.patch.object(isolation_mod, "os", SimpleNamespace(**{
                    k: getattr(os, k) for k in dir(os) if k != "getuid"
                })):
                    roots = isolation_mod.hidden_roots([sample_path], extra=[extra_dir])
            else:
                roots = isolation_mod.hidden_roots([sample_path], extra=[extra_dir])

            home = Path.home().resolve()
            resolved_extra = extra_dir.resolve()
            self.assertIn(home, roots)
            if home not in resolved_extra.parents and resolved_extra != home:
                self.assertIn(resolved_extra, roots)

    def test_sandbox_available_returns_false_on_non_linux_without_spawning_unshare(self):
        prev = kernel_mod._SANDBOX
        try:
            kernel_mod._SANDBOX = None
            with mock.patch.object(kernel_mod.sys, "platform", "win32"), \
                 mock.patch.object(kernel_mod.subprocess, "run") as run_mock:
                self.assertFalse(kernel_mod.sandbox_available())
                run_mock.assert_not_called()
        finally:
            kernel_mod._SANDBOX = prev

    def test_kernel_starts_with_auto_isolation_and_enforces_file_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "kernel.log"
            outside_file = Path(tmp) / "secret.txt"
            outside_file.write_text("top-secret", encoding="utf-8")
            opts = {
                "endpoint": "http://127.0.0.1:1",
                "episode_id": "win-iso-test",
                "embodiment": "none",
                "skills": [],
                "isolation": "auto",
            }
            k = kernel_mod.Kernel(
                "harness.runtime.execution.session:create_session",
                opts,
                log_path=log,
                start_timeout=20.0,
            )
            try:
                ok_res = k.run("print(2 + 3)", 10.0)
                self.assertEqual(ok_res.get("status"), "ok", ok_res)
                self.assertEqual((ok_res.get("stdout") or "").strip(), "5")

                blocked = k.run(f"open({str(outside_file)!r}).read()", 10.0)
                self.assertEqual(blocked.get("status"), "error", blocked)
                # In the sandbox, its fresh /tmp hides the file; without it, the file guard refuses it.
                expected = "FileNotFoundError" if kernel_mod.sandbox_available() else "PermissionError"
                self.assertIn(expected, str(blocked.get("error") or ""))
            finally:
                k.close()

class CodexMcpApprovalTests(unittest.TestCase):
    def test_host_bridge_detection_supports_codex_dot_names_and_rejects_spoofs(self):
        # Codex ACP dot-separated titles and structured server payloads
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp.harness-host.life__recall"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp.harness-host.life__commons"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("mcp.harness-host.end_turn_silent"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("Run mcp.harness-host.life__recall"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host/life__recall"))
        self.assertTrue(approval_ssot.is_host_bridge_tool("harness-host:life__recall"))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "execute",
            "title": "mcp.harness-host.life__recall",
            "rawInput": {"server": "harness-host", "tool": "life__recall", "arguments": {"query": "x"}},
        }))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "kind": "execute",
            "title": "MCP tool call approval",
            "rawInput": {"serverName": "harness-host", "description": "Allow tool call"},
        }))
        self.assertTrue(approval_ssot.is_host_bridge_tool({
            "toolCall": {"title": "mcp.harness-host.life__commons"}
        }))

        # Must NOT false-positive on external tools, spoofed prefixes/suffixes, or shell commands
        self.assertFalse(approval_ssot.is_host_bridge_tool("mcp.github.create_pr"))
        self.assertFalse(approval_ssot.is_host_bridge_tool("harness-host-evil.life__recall"))
        self.assertFalse(approval_ssot.is_host_bridge_tool("mcp_my-harness-host_life__recall"))
        self.assertFalse(approval_ssot.is_host_bridge_tool({
            "kind": "execute",
            "title": "Run shell command",
            "rawInput": {"command": "echo harness-host", "server": "harness-host"},
        }))


if __name__ == "__main__":
    unittest.main()
