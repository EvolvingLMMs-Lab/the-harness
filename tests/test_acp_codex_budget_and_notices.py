"""Regression and contract tests for:
1. Bridging Harness `instructions.max_bytes` -> Codex `project_doc_max_bytes`
   (a launch + host.session_adapter).
2. Advertising ACP `clientCapabilities.session.notices = {}` and routing
   `sessionUpdate == "notice"` into structured `external_notice` trace events without
   polluting assistant reply bubbles or transcript output.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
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

from harness_external_agents import host as ext_host
from harness_external_agents.acp import AcpSession
from harness_external_agents.adapters import adapter_of
from types import SimpleNamespace

from harness.settings import Settings

NOTICE_ACP_STUB = r"""
import json, sys

log_path = sys.argv[1]

def log(obj):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj) + "\n")

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

supports_notices = False

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    log(msg)
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        caps = params.get("clientCapabilities") or {}
        notices_cap = (caps.get("session") or {}).get("notices")
        supports_notices = isinstance(notices_cap, dict)
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": {
                    "loadSession": True,
                    "sessionCapabilities": {"resume": {}, "close": {}},
                },
            },
        })
    elif method == "session/new":
        sid = "sess-notice-1"
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}})
        if supports_notices:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "notice",
                        "severity": "warning",
                        "title": "AGENTS.md truncated at 32768 bytes",
                        "description": "Increase project_doc_max_bytes to load the full file.",
                    },
                },
            })
    elif method in ("session/load", "session/resume"):
        sid = params.get("sessionId") or "sess-notice-1"
        if supports_notices:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "notice",
                        "severity": "info",
                        "title": "Replayed notice",
                    },
                },
            })
        send({"jsonrpc": "2.0", "id": mid, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        sid = params.get("sessionId") or "sess-notice-1"
        if supports_notices:
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "notice",
                        "severity": "warning",
                        "title": "In-turn diagnostic warning",
                        "description": "Should never become assistant prose",
                    },
                },
            })
        send({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Clean assistant reply."},
                },
            },
        })
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
"""


class TestCodexBudgetAndAcpNotices(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True)
        self.home_dir = self.root / "home"
        self.home_dir.mkdir(parents=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_HOME": str(self.home_dir),
            },
        )
        self._env_patch.start()
        os.environ.pop("CODEX_HOME", None)  # which would come before the home that a test gives
        self.addCleanup(self._env_patch.stop)
        self.addCleanup(self._tmp.cleanup)

    def _make_run(self, *, argv, environment, instructions_cfg=None):
        """How a coding session with Codex is launched: `launch()` gives the command and the environment."""
        if instructions_cfg is not None:
            Settings(self.data_dir).update({"instructions": instructions_cfg})
        return SimpleNamespace(launch=lambda: adapter_of("acp:codex-acp").with_instructions(argv, environment))

    def test_01_codex_bridges_instructions_max_bytes_and_respects_user_higher(self):
        fake_home = self.root / "u-home"
        (fake_home / ".codex").mkdir(parents=True)
        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}

        # Default Harness settings.py max_bytes = 65536 bridges into CODEX_CONFIG (and -c for native binary).
        native = self._make_run(argv=["codex-acp"], environment=base_env)
        argv, env = native.launch()
        self.assertIn("-c", argv)
        self.assertIn("project_doc_max_bytes=65536", argv)
        self.assertEqual(json.loads(env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)
        self.assertNotIn("CODEX_HOME", env)

        # Node wrapper gets CODEX_CONFIG without -c flags.
        node = self._make_run(argv=["node", "/opt/codex-acp/dist/index.js"], environment=base_env)
        n_argv, n_env = node.launch()
        self.assertEqual(n_argv, ["node", "/opt/codex-acp/dist/index.js"])
        self.assertEqual(json.loads(n_env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)

        # User ~/.codex/config.toml with a HIGHER value (131072) is never downgraded.
        (fake_home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 131072\n", encoding="utf-8")
        higher = self._make_run(argv=["codex-acp"], environment=base_env)
        h_argv, h_env = higher.launch()
        self.assertEqual(h_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", h_env or {})

        # User ~/.codex/config.toml with a LOWER value (16384) IS raised to Harness's 65536.
        (fake_home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 16384\n", encoding="utf-8")
        lower = self._make_run(argv=["codex-acp"], environment=base_env)
        l_argv, l_env = lower.launch()
        self.assertIn("project_doc_max_bytes=65536", l_argv)
        self.assertEqual(json.loads(l_env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)

        # Existing CODEX_CONFIG env with >= target is preserved and not downgraded.
        env_with_higher = {**base_env, "CODEX_CONFIG": json.dumps({"project_doc_max_bytes": 98304, "model": "o3"})}
        env_hi = self._make_run(argv=["codex-acp"], environment=env_with_higher)
        eh_argv, eh_env = env_hi.launch()
        self.assertEqual(eh_argv, ["codex-acp"])
        self.assertEqual(json.loads(eh_env["CODEX_CONFIG"]), {"project_doc_max_bytes": 98304, "model": "o3"})

        # The settings of the instructions (load="off" skips the override).
        off_run = self._make_run(argv=["codex-acp"], environment=base_env, instructions_cfg={"load": "off"})
        off_argv, off_env = off_run.launch()
        self.assertEqual(off_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", off_env or {})

        zero_run = self._make_run(argv=["codex-acp"], environment=base_env, instructions_cfg={"load": "all", "max_bytes": 0})
        z_argv, z_env = zero_run.launch()
        self.assertEqual(z_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", z_env or {})

        custom_run = self._make_run(argv=["codex-acp"], environment=base_env, instructions_cfg={"load": "all", "max_bytes": 81920})
        c_argv, c_env = custom_run.launch()
        self.assertIn("project_doc_max_bytes=81920", c_argv)
        self.assertEqual(json.loads(c_env["CODEX_CONFIG"])["project_doc_max_bytes"], 81920)

    def test_03_host_session_adapter_bridges_codex(self):
        fake_home = self.root / "scope-home"
        (fake_home / ".codex").mkdir(parents=True)

        # Changing Settings(data()) updates the bridged budget on host.session_adapter for acp:codex-acp.
        Settings(self.data_dir).update({"instructions": {"max_bytes": 90000}})
        proj = self.root / "host-proj"
        proj.mkdir()
        fake_settings = {"argv": [sys.executable, "-c", "pass"], "env": []}
        with mock.patch.object(ext_host, "_acp_settings", return_value=fake_settings), mock.patch.dict(
            os.environ, {"HOME": str(fake_home), "USERPROFILE": str(fake_home)}, clear=False
        ):
            session = ext_host.session_adapter(
                "acp:codex-acp",
                self.root / "host-sess",
                cwd=proj,
                isolation=None,
                model=None,
                effort=None,
            )
        self.assertIsInstance(session, AcpSession)
        self.assertEqual(json.loads(session.environment["CODEX_CONFIG"])["project_doc_max_bytes"], 90000)

    def test_05_acp_session_advertises_notices_and_routes_to_external_notice(self):
        stub = self.root / "notice_stub_sess.py"
        stub.write_text(NOTICE_ACP_STUB, encoding="utf-8")
        log_path = self.root / "notice_stub_sess.jsonl"
        proj = self.root / "sess-proj"
        proj.mkdir()

        session = AcpSession(
            self.root / "acp-sess-trace",
            "acp:custom/notice-test",
            proj,
            [sys.executable, "-u", str(stub), str(log_path)],
        )
        trace_events: list[dict] = []
        idle_after_reply = threading.Event()

        def on_event(row):
            trace_events.append(row)
            if row.get("event") == "external_turn_end":
                idle_after_reply.set()

        session.trace.subscribe(on_event)
        session.start("hello", ())
        try:
            self.assertTrue(idle_after_reply.wait(timeout=15), "AcpSession turn did not complete")
        finally:
            session.close()

        wire_msgs = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        init_req = next(m for m in wire_msgs if m.get("method") == "initialize")
        self.assertEqual((init_req["params"]["clientCapabilities"].get("session") or {}).get("notices"), {})

        notices = [ev for ev in trace_events if ev.get("event") == "external_notice"]
        titles = [n.get("title") for n in notices]
        self.assertIn("AGENTS.md truncated at 32768 bytes", titles)
        self.assertIn("In-turn diagnostic warning", titles)

        agent_msgs = [ev.get("text") for ev in trace_events if ev.get("event") == "agent_message"]
        self.assertEqual(agent_msgs, ["Clean assistant reply."])
        chunk_text = "".join(ev.get("text", "") for ev in trace_events if ev.get("event") == "external_message_chunk")
        self.assertEqual(chunk_text, "Clean assistant reply.")

if __name__ == "__main__":
    unittest.main()
