"""Regression and contract tests for:
1. Bridging Harness `instructions.max_bytes` -> Codex `project_doc_max_bytes`
   (unrestricted + restricted isolated home + restricted keyring fallback + host.session_adapter
   + SharedPeerPool scope key consistency).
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
import tomllib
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
from harness_external_agents.acp_runtime import SharedPeerPool
from types import SimpleNamespace

from restricted_run import RestrictedRun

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
        self.addCleanup(self._env_patch.stop)
        self.pool = SharedPeerPool()
        self.addCleanup(self.pool.close_all)
        self.addCleanup(self._tmp.cleanup)

    def _make_run(
        self,
        name: str,
        *,
        agent: str = "acp:codex-acp",
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
        shared_room: bool = False,
        authority: str = "owner",
        instructions_cfg: dict | None = None,
        restore: dict | None = None,
    ):
        cfg = SimpleNamespace(main={"backend": "acp", "agent": agent, "model": "default"}, runtime={})
        cfg.runtime = dict(getattr(cfg, "runtime", None) or {})
        if shared_room:
            cfg.runtime["shared_room"] = True
        if instructions_cfg is not None:
            cfg.runtime["instructions"] = dict(instructions_cfg)
        cwd = self.root / f"cwd-{name}"
        cwd.mkdir(parents=True, exist_ok=True)
        return RestrictedRun(
            cfg,
            self.root / f"run-{name}",
            list(argv or ["codex-acp"]),
            cwd=cwd,
            environment=environment,
            authority=authority,
            restore=restore,
            peer_pool=self.pool,
        )

    def test_01_unrestricted_codex_bridges_instructions_max_bytes_and_respects_user_higher(self):
        fake_home = self.root / "u-home"
        (fake_home / ".codex").mkdir(parents=True)
        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}

        # Default Harness settings.py max_bytes = 65536 bridges into CODEX_CONFIG (and -c for native binary).
        native = self._make_run("unres-native", argv=["codex-acp"], environment=base_env)
        argv, env = native.launch()
        self.assertIn("-c", argv)
        self.assertIn("project_doc_max_bytes=65536", argv)
        self.assertEqual(json.loads(env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)
        self.assertNotIn("CODEX_HOME", env)

        # Node wrapper gets CODEX_CONFIG without -c flags.
        node = self._make_run("unres-node", argv=["node", "/opt/codex-acp/dist/index.js"], environment=base_env)
        n_argv, n_env = node.launch()
        self.assertEqual(n_argv, ["node", "/opt/codex-acp/dist/index.js"])
        self.assertEqual(json.loads(n_env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)

        # User ~/.codex/config.toml with a HIGHER value (131072) is never downgraded.
        (fake_home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 131072\n", encoding="utf-8")
        higher = self._make_run("unres-higher", argv=["codex-acp"], environment=base_env)
        h_argv, h_env = higher.launch()
        self.assertEqual(h_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", h_env or {})

        # User ~/.codex/config.toml with a LOWER value (16384) IS raised to Harness's 65536.
        (fake_home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 16384\n", encoding="utf-8")
        lower = self._make_run("unres-lower", argv=["codex-acp"], environment=base_env)
        l_argv, l_env = lower.launch()
        self.assertIn("project_doc_max_bytes=65536", l_argv)
        self.assertEqual(json.loads(l_env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)

        # Existing CODEX_CONFIG env with >= target is preserved and not downgraded.
        env_with_higher = {**base_env, "CODEX_CONFIG": json.dumps({"project_doc_max_bytes": 98304, "model": "o3"})}
        env_hi = self._make_run("unres-env-hi", argv=["codex-acp"], environment=env_with_higher)
        eh_argv, eh_env = env_hi.launch()
        self.assertEqual(eh_argv, ["codex-acp"])
        self.assertEqual(json.loads(eh_env["CODEX_CONFIG"]), {"project_doc_max_bytes": 98304, "model": "o3"})

        # Explicit config.runtime["instructions"] overrides settings (load="off" or max_bytes=0 skips override).
        off_run = self._make_run("unres-off", argv=["codex-acp"], environment=base_env, instructions_cfg={"load": "off"})
        off_argv, off_env = off_run.launch()
        self.assertEqual(off_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", off_env or {})

        zero_run = self._make_run("unres-zero", argv=["codex-acp"], environment=base_env, instructions_cfg={"max_bytes": 0})
        z_argv, z_env = zero_run.launch()
        self.assertEqual(z_argv, ["codex-acp"])
        self.assertNotIn("CODEX_CONFIG", z_env or {})

        custom_run = self._make_run(
            "unres-custom", argv=["codex-acp"], environment=base_env, instructions_cfg={"max_bytes": 81920}
        )
        c_argv, c_env = custom_run.launch()
        self.assertIn("project_doc_max_bytes=81920", c_argv)
        self.assertEqual(json.loads(c_env["CODEX_CONFIG"])["project_doc_max_bytes"], 81920)

    def test_02_restricted_codex_bridges_budget_in_isolated_home_and_keyring_fallback(self):
        # (a) Isolated CODEX_HOME/config.toml path
        iso_home = self.root / "r-iso-home"
        (iso_home / ".codex").mkdir(parents=True)
        (iso_home / ".codex" / "config.toml").write_text('model = "gpt-5.3-codex"\n', encoding="utf-8")
        (iso_home / ".codex" / "auth.json").write_text('{"tokens": {"access_token": "tok"}}\n', encoding="utf-8")
        iso_env = {"PATH": "/usr/bin", "HOME": str(iso_home), "USERPROFILE": str(iso_home)}

        run_iso = self._make_run("restr-iso", argv=["codex-acp"], environment=iso_env, shared_room=True)
        _, launch_env = run_iso.launch()
        cfg_toml = tomllib.loads((Path(launch_env["CODEX_HOME"]) / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(cfg_toml.get("project_doc_max_bytes"), 65536)
        run_iso.close()

        # User's higher project_doc_max_bytes in config.toml is preserved in isolated home.
        (iso_home / ".codex" / "config.toml").write_text(
            'model = "gpt-5.3-codex"\nproject_doc_max_bytes = 131072\n', encoding="utf-8"
        )
        run_iso_hi = self._make_run("restr-iso-hi", argv=["codex-acp"], environment=iso_env, shared_room=True)
        _, launch_env_hi = run_iso_hi.launch()
        cfg_toml_hi = tomllib.loads((Path(launch_env_hi["CODEX_HOME"]) / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(cfg_toml_hi.get("project_doc_max_bytes"), 131072)
        run_iso_hi.close()

        # (b) Keyring-only fallback path
        kr_home = self.root / "r-kr-home"
        (kr_home / ".codex").mkdir(parents=True)
        (kr_home / ".codex" / "config.toml").write_text('cli_auth_credentials_store = "keyring"\n', encoding="utf-8")
        kr_env = {"PATH": "/usr/bin", "HOME": str(kr_home), "USERPROFILE": str(kr_home)}

        run_kr = self._make_run("restr-kr", argv=["codex-acp"], environment=kr_env, shared_room=True, authority="other")
        kr_argv, kr_launch_env = run_kr.launch()
        self.assertIn("project_doc_max_bytes=65536", kr_argv)
        self.assertEqual(json.loads(kr_launch_env["CODEX_CONFIG"])["project_doc_max_bytes"], 65536)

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
