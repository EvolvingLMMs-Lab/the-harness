"""Regression and contract tests for pinning `ANTHROPIC_MODEL` on Claude Code ACP launches.

Prevents `@agentclientprotocol/claude-agent-acp` from overriding a resumed session's model
with a global `~/.claude/settings.json` `"model"` default during idle-hibernate `session/resume`
(which otherwise causes paired `/model <global>` -> `/model <configured>` ping-pong).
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
from harness_external_agents.acp_runtime import (
    SharedPeerPool,
    apply_claude_model_env,
    claude_launch_model,
    is_claude_agent,
)
from harness_external_agents.conversation import AcpConversationRun
from test_acp_conversation_run import _DummyConfig

# Simulates @agentclientprotocol/claude-agent-acp's session/resume model resolution order:
#   1. ANTHROPIC_MODEL env var
#   2. global ~/.claude/settings.json "model" (passed via argv[2])
#   3. resumed transcript model
CLAUDE_RESUME_STUB = r"""
import json, os, sys

log_path = sys.argv[1]
global_settings_model = sys.argv[2]
transcript_model = sys.argv[3]

def log(obj):
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj) + "\n")

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

def model_options(current):
    return [
        {
            "id": "model",
            "category": "model",
            "name": "Model",
            "type": "select",
            "currentValue": current,
            "options": [
                {"value": "claude-opus-5-5[1m]", "name": "Opus 5.5"},
                {"value": "claude-fable-5-2[1m]", "name": "Fable 5.2"},
            ],
        }
    ]

log({"event": "started", "anthropic_model": os.environ.get("ANTHROPIC_MODEL")})
current_model = os.environ.get("ANTHROPIC_MODEL") or global_settings_model or transcript_model

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    log({"method": method, "params": params})

    if method == "initialize":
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
        current_model = os.environ.get("ANTHROPIC_MODEL") or global_settings_model or transcript_model
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": "claude-sess-1",
                "configOptions": model_options(current_model),
            },
        })
    elif method in ("session/resume", "session/load"):
        sid = params.get("sessionId") or "claude-sess-1"
        resumed_model = os.environ.get("ANTHROPIC_MODEL") or global_settings_model or transcript_model
        if resumed_model != transcript_model:
            log({"event": "forced_model_switch", "to": resumed_model})
        current_model = resumed_model
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "sessionId": sid,
                "configOptions": model_options(current_model),
            },
        })
    elif method == "session/set_config_option":
        if params.get("configId") == "model":
            current_model = str(params.get("value") or current_model)
            log({"event": "set_config_model", "to": current_model})
        send({
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"configOptions": model_options(current_model)},
        })
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
"""


class TestClaudeAcpResumeModelEnv(unittest.TestCase):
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
                "HARNESS_TEST_INHERITED_SENTINEL": "keep-me",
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
        agent: str = "acp:claude-acp",
        model: str | None = "claude-opus-5-5[1m]",
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
        shared_room: bool = False,
        authority: str = "owner",
        restore: dict | None = None,
    ) -> AcpConversationRun:
        cfg = _DummyConfig(agent=agent, model=model)
        cfg.runtime = {"shared_room": True} if shared_room else {}
        cwd = self.root / f"cwd-{name}"
        cwd.mkdir(parents=True, exist_ok=True)
        return AcpConversationRun(
            cfg,
            self.root / f"run-{name}",
            list(argv or ["claude-agent-acp"]),
            cwd=cwd,
            environment=environment,
            authority=authority,
            restore=restore,
            peer_pool=self.pool,
        )

    def test_01_ssot_helpers_pin_only_explicit_non_default_claude_models(self):
        self.assertTrue(is_claude_agent("acp:claude-acp"))
        self.assertTrue(is_claude_agent("acp:claude-code"))
        self.assertTrue(is_claude_agent("ACP:CUSTOM/CLAUDE-DEV"))
        self.assertFalse(is_claude_agent("acp:codex-acp"))
        self.assertFalse(is_claude_agent("acp:antigravity"))
        self.assertFalse(is_claude_agent("acp:cursor"))
        self.assertFalse(is_claude_agent(None))

        self.assertEqual(claude_launch_model("acp:claude-acp", "opus"), "opus")
        self.assertEqual(claude_launch_model("acp:claude-acp", "  claude-opus-5-5[1m]  "), "claude-opus-5-5[1m]")
        for skipped in (None, "", "   ", "default", "DEFAULT", " Default "):
            self.assertIsNone(claude_launch_model("acp:claude-acp", skipped))
        for other_agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor", "acp:gemini"):
            self.assertIsNone(claude_launch_model(other_agent, "claude-opus-5-5[1m]"))

        # Explicit dict is never mutated and stale ANTHROPIC_MODEL is replaced on explicit Claude model.
        caller_env = {"PATH": "/usr/bin", "ANTHROPIC_MODEL": "claude-fable-5-2[1m]"}
        pinned_env = apply_claude_model_env("acp:claude-acp", caller_env, "claude-opus-5-5[1m]")
        self.assertEqual(caller_env["ANTHROPIC_MODEL"], "claude-fable-5-2[1m]")
        self.assertIsNot(pinned_env, caller_env)
        self.assertEqual(pinned_env["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")
        self.assertEqual(pinned_env["PATH"], "/usr/bin")

        # When env is None and pinning applies, inherited os.environ is preserved.
        from_none = apply_claude_model_env("acp:claude-acp", None, "opus")
        self.assertIsInstance(from_none, dict)
        self.assertEqual(from_none["ANTHROPIC_MODEL"], "opus")
        self.assertEqual(from_none["HARNESS_TEST_INHERITED_SENTINEL"], "keep-me")

        # default/empty/None and non-Claude adapters leave env untouched (and None stays None).
        for skipped in (None, "", "default", "DEFAULT"):
            self.assertIsNone(apply_claude_model_env("acp:claude-acp", None, skipped))
            unchanged = apply_claude_model_env("acp:claude-acp", caller_env, skipped)
            self.assertEqual(unchanged, caller_env)
            self.assertIsNot(unchanged, caller_env)
        for other_agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor"):
            self.assertIsNone(apply_claude_model_env(other_agent, None, "opus"))
            unchanged = apply_claude_model_env(other_agent, {"PATH": "/usr/bin"}, "opus")
            self.assertEqual(unchanged, {"PATH": "/usr/bin"})
            self.assertNotIn("ANTHROPIC_MODEL", unchanged)

    def test_02_conversation_run_unrestricted_and_restricted_launch_and_scope_key(self):
        base_env = {"PATH": "/usr/bin"}

        # (a) Unrestricted Claude with explicit model + explicit env dict (non-mutating).
        run_opus = self._make_run("unres-opus", model="opus", environment=base_env)
        _, env_opus = run_opus._prepare_peer_launch()
        self.assertEqual(env_opus["ANTHROPIC_MODEL"], "opus")
        self.assertEqual(env_opus["PATH"], "/usr/bin")
        self.assertNotIn("ANTHROPIC_MODEL", base_env)
        self.assertIn("claude_model=opus", str(run_opus._compute_peer_scope_key()))

        # (b) Unrestricted Claude with environment=None preserves os.environ.
        run_none_env = self._make_run("unres-none-env", model="claude-opus-5-5[1m]", environment=None)
        _, env_none = run_none_env._prepare_peer_launch()
        self.assertIsInstance(env_none, dict)
        self.assertEqual(env_none["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")
        self.assertEqual(env_none["HARNESS_TEST_INHERITED_SENTINEL"], "keep-me")
        self.assertIn("claude_model=claude-opus-5-5[1m]", str(run_none_env._compute_peer_scope_key()))

        # Different explicit Claude models produce distinct peer scope keys.
        run_fable = self._make_run("unres-fable", model="claude-fable-5-2[1m]", environment=base_env)
        self.assertNotEqual(run_none_env._compute_peer_scope_key(), run_fable._compute_peer_scope_key())

        # (c) Restricted Claude (shared_room and authority='other') pins BOTH lockdown & ANTHROPIC_MODEL.
        for label, kw in (("shared", {"shared_room": True}), ("other", {"authority": "other"})):
            r = self._make_run(f"restr-{label}", model="claude-opus-5-5[1m]", environment=base_env, **kw)
            _, renv = r._prepare_peer_launch()
            self.assertEqual(renv["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
            self.assertEqual(renv["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")
            scope = str(r._compute_peer_scope_key())
            self.assertTrue(scope.startswith("restricted:"))
            self.assertIn("claude_model=claude-opus-5-5[1m]", scope)

        # (d) Restricted Claude with environment=None also preserves inherited env + lockdown + model.
        r_none = self._make_run("restr-none", model="opus", environment=None, shared_room=True)
        _, r_none_env = r_none._prepare_peer_launch()
        self.assertEqual(r_none_env["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
        self.assertEqual(r_none_env["ANTHROPIC_MODEL"], "opus")
        self.assertEqual(r_none_env["HARNESS_TEST_INHERITED_SENTINEL"], "keep-me")

        # (e) default / empty / None models do NOT inject ANTHROPIC_MODEL or claude_model= scope key.
        for skipped in ("default", "", None):
            u = self._make_run(f"skip-u-{skipped}", model=skipped, environment=base_env)
            _, uenv = u._prepare_peer_launch()
            self.assertNotIn("ANTHROPIC_MODEL", uenv or {})
            self.assertNotIn("claude_model=", str(u._compute_peer_scope_key() or ""))

            u_none = self._make_run(f"skip-unone-{skipped}", model=skipped, environment=None)
            _, u_none_env = u_none._prepare_peer_launch()
            self.assertIsNone(u_none_env)

            rr = self._make_run(f"skip-r-{skipped}", model=skipped, environment=base_env, shared_room=True)
            _, rrenv = rr._prepare_peer_launch()
            self.assertEqual(rrenv["ENABLE_CLAUDEAI_MCP_SERVERS"], "false")
            self.assertNotIn("ANTHROPIC_MODEL", rrenv)
            self.assertNotIn("claude_model=", str(rr._compute_peer_scope_key() or ""))

        # (f) Updating run.model before a subsequent open updates both scope key and launch env.
        run_opus.model = "claude-fable-5-2[1m]"
        _, env_updated = run_opus._prepare_peer_launch()
        self.assertEqual(env_updated["ANTHROPIC_MODEL"], "claude-fable-5-2[1m]")
        self.assertIn("claude_model=claude-fable-5-2[1m]", str(run_opus._compute_peer_scope_key()))

        # (g) Non-Claude adapters never receive ANTHROPIC_MODEL or claude_model= scope key.
        for agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor"):
            nc = self._make_run(f"nc-{agent.split(':')[1]}", agent=agent, model="claude-opus-5-5[1m]", environment=base_env)
            _, nc_env = nc._prepare_peer_launch()
            self.assertNotIn("ANTHROPIC_MODEL", nc_env or {})
            self.assertNotIn("claude_model=", str(nc._compute_peer_scope_key() or ""))

    def test_03_host_session_adapter_pins_anthropic_model_for_claude_only(self):
        proj = self.root / "proj"
        proj.mkdir()
        fake_settings = {"argv": [sys.executable, "-c", "pass"], "env": []}

        with mock.patch.object(ext_host, "_acp_settings", return_value=fake_settings):
            s_explicit = ext_host.session_adapter(
                "acp:claude-acp",
                self.root / "sess-claude-explicit",
                cwd=proj,
                isolation=None,
                model="claude-opus-5-5[1m]",
                effort=None,
            )
            self.assertIsInstance(s_explicit, AcpSession)
            self.assertEqual(s_explicit.environment["ANTHROPIC_MODEL"], "claude-opus-5-5[1m]")

            s_alias = ext_host.session_adapter(
                "acp:claude-acp",
                self.root / "sess-claude-alias",
                cwd=proj,
                isolation=None,
                model="opus",
                effort=None,
            )
            self.assertEqual(s_alias.environment["ANTHROPIC_MODEL"], "opus")

            for idx, skipped in enumerate(("default", "", None)):
                s_skip = ext_host.session_adapter(
                    "acp:claude-acp",
                    self.root / f"sess-claude-skip-{idx}",
                    cwd=proj,
                    isolation=None,
                    model=skipped,
                    effort=None,
                )
                self.assertNotIn("ANTHROPIC_MODEL", s_skip.environment or {})

            for agent in ("acp:codex-acp", "acp:antigravity", "acp:cursor"):
                s_other = ext_host.session_adapter(
                    agent,
                    self.root / f"sess-other-{agent.split(':')[1]}",
                    cwd=proj,
                    isolation=None,
                    model="claude-opus-5-5[1m]",
                    effort=None,
                )
                self.assertNotIn("ANTHROPIC_MODEL", s_other.environment or {})

    def test_04_end_to_end_claude_session_resume_avoids_model_ping_pong(self):
        stub = self.root / "claude_resume_stub.py"
        stub.write_text(CLAUDE_RESUME_STUB, encoding="utf-8")
        log_path = self.root / "claude_resume_stub.jsonl"

        run_dir = self.root / "run-e2e-resume"
        cwd = self.root / "cwd-e2e-resume"
        cwd.mkdir(parents=True, exist_ok=True)
        cfg = _DummyConfig(agent="acp:claude-acp", model="claude-opus-5-5[1m]")
        cfg.runtime = {}
        argv = [sys.executable, "-u", str(stub), str(log_path), "claude-fable-5-2[1m]", "claude-opus-5-5[1m]"]

        # First run creates and saves the Claude ACP session, then closes (simulating idle hibernate).
        run1 = AcpConversationRun(cfg, run_dir, argv, cwd=cwd, peer_pool=self.pool)
        ready1 = threading.Event()
        run1.trace.subscribe(lambda row: ready1.set() if row.get("event") == "state" and row.get("status") == "IDLE" else None)
        t1 = threading.Thread(target=run1.run, daemon=True)
        t1.start()
        try:
            self.assertTrue(ready1.wait(timeout=15), f"run1 failed to reach IDLE: {run1.summary}")
        finally:
            run1.close()
            t1.join(timeout=5)

        # Close all peers to force a fresh subprocess spawn on wake (like post-hibernate/restart).
        self.pool.close_all()
        log_path.write_text("", encoding="utf-8")

        saved = json.loads((run_dir / "conversation.json").read_text(encoding="utf-8"))
        run2 = AcpConversationRun(cfg, run_dir, argv, cwd=cwd, restore=saved, peer_pool=self.pool)
        ready2 = threading.Event()
        run2.trace.subscribe(lambda row: ready2.set() if row.get("event") == "state" and row.get("status") == "IDLE" else None)
        t2 = threading.Thread(target=run2.run, daemon=True)
        t2.start()
        try:
            self.assertTrue(ready2.wait(timeout=15), f"run2 failed to reach IDLE: {run2.summary}")
        finally:
            run2.close()
            t2.join(timeout=5)

        events = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        started = next(e for e in events if e.get("event") == "started")
        self.assertEqual(started["anthropic_model"], "claude-opus-5-5[1m]")
        self.assertTrue(any(e.get("method") == "session/resume" for e in events))
        self.assertEqual([e for e in events if e.get("event") == "forced_model_switch"], [])
        self.assertEqual([e for e in events if e.get("event") == "set_config_model"], [])


if __name__ == "__main__":
    unittest.main()
