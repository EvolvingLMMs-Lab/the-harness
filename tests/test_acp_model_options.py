"""End-to-end contract tests for ACP v1 parameterized model configOptions (Effort, Context, Fast, Thinking)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from harness import model_list, onboarding, providers
from harness.config import dumps
from harness_agent.chats import Chats
from harness_agent.life import Life
from harness_agent.state import Identity
from harness_external_agents import host as ext_host
from harness_external_agents.acp import AcpSession
from harness_external_agents.model import AcpModel


# Real stdio ACP v1 stub mirroring Cursor's parameterizedModelPicker + Claude's speed/model_config options.
STUB_ACP = r"""
import json, sys

state = {
    "parameterized": False,
    "model": "grok-4.7",
    "mode": "agent",
    "opts": {
        "grok-4.7": {"context": "256k", "reasoning_effort": "high", "fast": "true"},
        "claude-opus-5": {"thinking": "true", "context": "300k", "effort": "high", "fast": "false"},
        "gpt-5-mini": {},
    },
    "calls": [],
}

def build_config_options():
    if not state["parameterized"]:
        return [
            {"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": state["mode"],
             "options": [{"value": "agent", "name": "Agent"}, {"value": "ask", "name": "Ask"}]},
            {"id": "model", "name": "Model", "category": "model", "type": "select",
             "currentValue": "grok-4.7[context=256k,reasoning_effort=high,fast=true]",
             "options": [
                 {"value": "grok-4.7[context=256k,reasoning_effort=high,fast=true]", "name": "grok-4.7"},
             ]},
        ]
    cur = state["model"]
    vals = state["opts"][cur]
    out = [
        {"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": state["mode"],
         "options": [{"value": "agent", "name": "Agent"}, {"value": "ask", "name": "Ask"}]},
        {"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": cur,
         "options": [
             {"group": "xAI", "options": [{"value": "grok-4.7", "name": "Grok 4.7"}]},
             {"group": "Anthropic", "options": [{"value": "claude-opus-5", "name": "Claude Opus 5"}]},
             {"value": "gpt-5-mini", "name": "GPT-5 Mini"},
         ]},
    ]
    if cur == "grok-4.7":
        out.extend([
            {"id": "context", "name": "Context", "category": "model_config", "type": "select",
             "currentValue": vals["context"],
             "options": [{"value": "256k", "name": "256K"}, {"value": "500k", "name": "500K"}]},
            {"id": "reasoning_effort", "name": "Effort", "category": "thought_level", "type": "select",
             "currentValue": vals["reasoning_effort"],
             "options": [
                 {"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"},
                 {"value": "high", "name": "High"}, {"value": "xhigh", "name": "Extra High"},
             ]},
            {"id": "fast", "name": "Fast", "category": "model_config", "type": "select",
             "currentValue": vals["fast"],
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
        ])
    elif cur == "claude-opus-5":
        out.extend([
            {"id": "thinking", "name": "Thinking", "category": "thought_level", "type": "select",
             "currentValue": vals["thinking"],
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "On"}]},
            {"id": "context", "name": "Context", "category": "model_config", "type": "select",
             "currentValue": vals["context"],
             "options": [{"value": "300k", "name": "300K"}, {"value": "1m", "name": "1M"}]},
            {"id": "effort", "name": "Effort", "category": "thought_level", "type": "select",
             "currentValue": vals["effort"],
             "options": [{"value": "medium", "name": "Medium"}, {"value": "high", "name": "High"}]},
            {"id": "fast", "name": "Fast", "category": "speed", "type": "select",
             "currentValue": vals["fast"],
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
        ])
    return out

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    msg = json.loads(line)
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        meta = (params.get("clientCapabilities") or {}).get("_meta") or {}
        state["parameterized"] = bool(meta.get("parameterizedModelPicker"))
        send({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1, "agentCapabilities": {}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "sessionId": "s1",
            "configOptions": build_config_options(),
        }})
    elif method == "session/set_config_option":
        cid, val = params["configId"], params["value"]
        state["calls"].append([cid, val])
        if cid == "model":
            state["model"] = val
        elif cid == "mode":
            state["mode"] = val
        else:
            state["opts"][state["model"]][cid] = val
        send({"jsonrpc": "2.0", "id": mid, "result": {"configOptions": build_config_options()}})
    elif method == "session/prompt":
        reply = json.dumps({"model": state["model"], "opts": state["opts"][state["model"]], "calls": state["calls"]})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "sessionId": "s1",
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply}},
        }})
        send({"jsonrpc": "2.0", "id": mid, "result": {"stopReason": "end_turn"}})
"""


class AcpModelConfigOptionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.stub = self.root / "stub_acp.py"
        self.stub.write_text(STUB_ACP, encoding="utf-8")
        self.argv = [sys.executable, str(self.stub)]

    def tearDown(self):
        self.tmp.cleanup()

    def test_acp_model_negotiates_parameterized_options_switches_models_and_migrates_legacy_brackets(self):
        # 1. Switch from default grok-4.7 -> claude-opus-5, then apply its model-specific options
        #    (thinking=false, context=1m, fast=true, effort=medium) via refreshed configOptions.
        model = AcpModel(
            {
                "agent": "acp:cursor",
                "model": "claude-opus-5",
                "reasoning_effort": "medium",
                "model_options": {"thinking": "false", "context": "1m", "fast": "true"},
            },
            self.argv,
        )
        try:
            reply = model("", {}, {"messages": [{"role": "user", "content": "ping"}]}, 30)
            info = json.loads(reply["choices"][0]["message"]["content"])
            self.assertEqual(info["model"], "claude-opus-5")
            self.assertEqual(
                info["opts"],
                {"thinking": "false", "context": "1m", "effort": "medium", "fast": "true"},
            )
            # Context window is seeded from `context=1m` -> 1_000_000
            conv = next(iter(model.sessions.values()))
            self.assertEqual(conv.window, 1_000_000)
        finally:
            model.close()

        # 2. Legacy bracket-encoded Cursor ID ("grok-4.7[context=500k,reasoning_effort=xhigh,fast=false]")
        #    works seamlessly with parameterizedModelPicker enabled, and explicit overrides win.
        legacy = AcpModel(
            {
                "agent": "acp:cursor",
                "model": "grok-4.7[context=500k,reasoning_effort=xhigh,fast=false]",
                "model_options": {"fast": "true"},
            },
            self.argv,
        )
        try:
            reply = legacy("", {}, {"messages": [{"role": "user", "content": "ping"}]}, 30)
            info = json.loads(reply["choices"][0]["message"]["content"])
            self.assertEqual(info["model"], "grok-4.7")
            self.assertEqual(
                info["opts"],
                {"context": "500k", "reasoning_effort": "xhigh", "fast": "true"},
            )
            conv = next(iter(legacy.sessions.values()))
            self.assertEqual(conv.window, 500_000)
        finally:
            legacy.close()

        # 3. Unknown or unsupported option for a minimal model (gpt-5-mini) fails loudly.
        bad = AcpModel(
            {"agent": "acp:cursor", "model": "gpt-5-mini", "model_options": {"fast": "true"}},
            self.argv,
        )
        try:
            with self.assertRaises(ValueError):
                bad("", {}, {"messages": [{"role": "user", "content": "ping"}]}, 30)
        finally:
            bad.close()

    def test_onboarding_discovers_all_non_mode_config_options_and_normalizes_legacy_entries(self):
        class FakeModule:
            @staticmethod
            def agents():
                return [{"id": "acp:cursor", "kind": "acp", "installed": True}]

            @staticmethod
            def session_adapter(provider, directory, *, cwd, isolation, model, effort):
                return AcpSession(directory, provider, cwd, self_argv, model=model, effort=effort)

        self_argv = self.argv
        with patch("harness.extensions.modules", return_value=[FakeModule()]):
            # Grok 4.7 discovery (grouped model options + effort_labels + context + fast)
            grok = onboarding._declared("acp:cursor", "grok-4.7")
            self.assertEqual([m["id"] for m in grok["models"]], ["grok-4.7", "claude-opus-5", "gpt-5-mini"])
            self.assertEqual(grok["efforts"], ["low", "medium", "high", "xhigh"])
            self.assertEqual(grok["effort_labels"]["xhigh"], "Extra High")
            self.assertEqual(grok["effort_default"], "high")
            opt_ids = [o["id"] for o in grok["options"]]
            self.assertEqual(opt_ids, ["context", "fast"])
            self.assertEqual([c["value"] for c in grok["options"][0]["options"]], ["256k", "500k"])

            # Claude Opus 5 discovery includes category="speed" (fast) AND category="model_config" (thinking, context)
            opus = onboarding._declared("acp:cursor", "claude-opus-5")
            self.assertEqual([o["id"] for o in opus["options"]], ["thinking", "context", "fast"])
            self.assertEqual(opus["efforts"], ["medium", "high"])

            # Legacy bracket-encoded entry gets normalized cleanly by described()
            with patch.object(onboarding, "prepare_agent", lambda *_a, **_kw: None):
                onboarding._OFFERED.clear()
                desc = onboarding.described(
                    self.root,
                    {"provider": "acp:cursor", "model": "grok-4.7[context=256k,reasoning_effort=high,fast=true]", "base_url": None},
                )
            self.assertEqual(desc["model"], "grok-4.7")
            self.assertEqual(desc["name"], "Grok 4.7")
            self.assertEqual(desc["efforts"], ["low", "medium", "high", "xhigh"])
            self.assertEqual([o["id"] for o in desc["options"]], ["context", "fast"])

    def test_model_list_providers_and_chat_persistence_roundtrip_model_options(self):
        # Parse legacy helper does NOT mangle non-kv suffixes like claude-fable-5-2[1m]
        self.assertIsNone(model_list.parse_legacy_cursor_model("claude-fable-5-2[1m]"))
        self.assertEqual(
            model_list.parse_legacy_cursor_model("grok-4.7[context=256k,reasoning_effort=high,fast=true]"),
            ("grok-4.7", "high", {"context": "256k", "fast": "true"}),
        )

        # Save model with ACP options to models.json and verify reload + validation + TOML role generation
        rows = model_list.models(
            self.root,
            {
                "action": "save",
                "provider": "acp:cursor",
                "model": "grok-4.7",
                "name": "Grok 4.7",
                "efforts": ["low", "medium", "high", "xhigh"],
                "effort_default": "high",
                "effort_labels": {"xhigh": "Extra High"},
                "options": [
                    {"id": "context", "name": "Context", "category": "model_config", "default": "256k",
                     "options": [{"value": "256k", "name": "256K"}, {"value": "500k", "name": "500K"}]},
                    {"id": "fast", "name": "Fast", "category": "model_config", "default": "true",
                     "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
                ],
            },
        )
        entry = rows[0]
        self.assertEqual([o["id"] for o in entry["options"]], ["context", "fast"])
        self.assertEqual(
            model_list.validate_model_options(entry, {"context": "500k", "fast": "false"}),
            {"context": "500k", "fast": "false"},
        )
        with self.assertRaises(ValueError):
            model_list.validate_model_options(entry, {"context": "999k"})

        role = providers.model_role(entry, {"reasoning_effort": "xhigh", "model_options": {"context": "500k", "fast": "false"}})
        self.assertEqual(role["model_options"], {"context": "500k", "fast": "false"})
        # TOML roundtrip
        import tomllib
        self.assertEqual(tomllib.loads(dumps({"main": role}))["main"]["model_options"], {"context": "500k", "fast": "false"})

        # Life.chat_change persists model_options in meta.json and passes them to model_factory
        seen_calls = []

        def fake_model(name=None, effort=None, model_options=None):
            seen_calls.append((name, effort, model_options))
            return object()

        ident = Identity("default", root=self.root / "identities", create=True)
        life = Life(ident, model=fake_model)
        chat_id = life.chats.new("Cursor options test")
        with patch("harness.sdk.data", return_value=self.root):
            life.chat_change(
                chat_id,
                "model",
                model=entry["id"],
                effort="xhigh",
                model_options={"context": "500k", "fast": "false"},
            )
            listing = {r["chat"]: r for r in life.chats.listing()}
            self.assertEqual(listing[chat_id]["effort"], "xhigh")
            self.assertEqual(listing[chat_id]["model_options"], {"context": "500k", "fast": "false"})
            life._model(chat_id)
            self.assertEqual(seen_calls[-1], (entry["id"], "xhigh", {"context": "500k", "fast": "false"}))

    def test_windows_node_cmd_unwrapping_and_environment_allowlist(self):
        # 1. Sibling node.exe + index.js (Cursor dist-package layout) unwraps directly
        pkg = self.root / "dist-package"
        pkg.mkdir()
        cmd = pkg / "cursor-agent.cmd"
        node = pkg / "node.exe"
        js = pkg / "index.js"
        for p in (cmd, node, js):
            p.write_text("", encoding="utf-8")

        with patch.object(ext_host.os, "name", "nt"):
            self.assertEqual(ext_host._unwrap_windows_node_cmd(cmd), [str(node), str(js)])
            with patch.object(ext_host.shutil, "which", return_value=str(cmd)):
                self.assertEqual(
                    ext_host.command({"argv": [str(cmd), "acp"]}),
                    [str(node.resolve()), str(js.resolve()), "acp"],
                )
        with patch.object(ext_host.os, "name", "posix"):
            self.assertIsNone(ext_host._unwrap_windows_node_cmd(cmd))

        # 2. Versioned layout (versions/<latest>/node.exe + index.js) picks newest version
        vroot = self.root / "versioned"
        for ver in ("2026.01.01", "2026.02.15"):
            d = vroot / "versions" / ver
            d.mkdir(parents=True)
            (d / "node.exe").write_text("", encoding="utf-8")
            (d / "index.js").write_text("", encoding="utf-8")
        vcmd = vroot / "agent.cmd"
        vcmd.write_text("", encoding="utf-8")
        with patch.object(ext_host.os, "name", "nt"):
            self.assertEqual(
                ext_host._unwrap_windows_node_cmd(vcmd),
                [str(vroot / "versions" / "2026.02.15" / "node.exe"),
                 str(vroot / "versions" / "2026.02.15" / "index.js")],
            )

        # 3. Non-node .cmd launcher returns None
        plain = self.root / "plain"
        plain.mkdir()
        plain_cmd = plain / "tool.cmd"
        plain_cmd.write_text("", encoding="utf-8")
        with patch.object(ext_host.os, "name", "nt"):
            self.assertIsNone(ext_host._unwrap_windows_node_cmd(plain_cmd))

        # 4. Proxy and NODE_COMPILE_CACHE vars are preserved in external agent env
        #    and headless ACP defaults enforce non-interactive Git/GCM/pager fail-fast.
        with patch.dict(
            ext_host.os.environ,
            {
                "HTTPS_PROXY": "http://127.0.0.1:7890",
                "NODE_COMPILE_CACHE": "/tmp/cache",
                "PAGER": "less",
                "GCM_INTERACTIVE": "auto",
            },
            clear=False,
        ):
            env = ext_host.environment({})
            self.assertEqual(env.get("HTTPS_PROXY"), "http://127.0.0.1:7890")
            self.assertEqual(env.get("NODE_COMPILE_CACHE"), "/tmp/cache")
            self.assertEqual(env.get("GIT_TERMINAL_PROMPT"), "0")
            self.assertEqual(env.get("GCM_INTERACTIVE"), "never")
            self.assertEqual(env.get("GIT_PAGER"), "cat")
            self.assertEqual(env.get("PAGER"), "cat")
            self.assertEqual(env.get("GH_PAGER"), "cat")
            self.assertEqual(env.get("SSH_ASKPASS_REQUIRE"), "never")

            # Explicit registry_env override still wins over non-interactive defaults
            overridden = ext_host.environment({"registry_env": {"GCM_INTERACTIVE": "always"}})
            self.assertEqual(overridden.get("GCM_INTERACTIVE"), "always")

            # Interactive PTY TerminalSession opts out of non-interactive overrides
            pty_env = ext_host.environment({}, noninteractive=False)
            self.assertNotIn("GIT_TERMINAL_PROMPT", pty_env)
            self.assertNotIn("GCM_INTERACTIVE", pty_env)

    def test_acp_peer_injects_noninteractive_defaults_on_spawn(self):
        from harness.core.procs import NONINTERACTIVE_SUBPROCESS_ENV
        from harness_external_agents.acp import Peer

        captured = {}

        class _DummyProc:
            stdin = None
            stdout = None

            def poll(self):
                return 0

        def fake_popen(argv, **kwargs):
            captured["env"] = kwargs.get("env")
            return _DummyProc()

        with patch("harness_external_agents.acp.subprocess.Popen", side_effect=fake_popen):
            Peer(["echo", "hi"], str(self.root), lambda _m: None, lambda _p: None, environment={"PATH": "/usr/bin"})
        for key, val in NONINTERACTIVE_SUBPROCESS_ENV.items():
            self.assertEqual(captured["env"].get(key), val)
        self.assertEqual(captured["env"].get("PATH"), "/usr/bin")

        # Direct Peer caller explicitly setting a key keeps its explicit override
        with patch("harness_external_agents.acp.subprocess.Popen", side_effect=fake_popen):
            Peer(
                ["echo", "hi"],
                str(self.root),
                lambda _m: None,
                lambda _p: None,
                environment={"PATH": "/usr/bin", "GIT_TERMINAL_PROMPT": "1"},
            )
        self.assertEqual(captured["env"].get("GIT_TERMINAL_PROMPT"), "1")
        self.assertEqual(captured["env"].get("GCM_INTERACTIVE"), "never")

    def test_warm_acp_probe_reuses_single_process_across_model_switches_and_recovers_on_crash(self):
        spawns = []
        self_argv = self.argv

        class CountingModule:
            @staticmethod
            def agents():
                return [{"id": "acp:cursor", "kind": "acp", "installed": True}]

            @staticmethod
            def session_adapter(provider, directory, *, cwd, isolation, model, effort):
                spawns.append((provider, model))
                return AcpSession(directory, provider, cwd, self_argv, model=model, effort=effort)

        onboarding.close_probes("acp:cursor")
        onboarding._OFFERED.clear()
        try:
            with patch("harness.extensions.modules", return_value=[CountingModule()]), \
                 patch.object(onboarding, "prepare_agent", lambda *_a, **_kw: None):
                # 1. Initial catalog probe + switching across 3 models must reuse ONE ACP process
                c0 = onboarding.offered(self.root, "acp:cursor", None)
                self.assertEqual(c0["current"], "grok-4.7")
                # Current model is already cached from the initial probe -> 0 extra work
                self.assertIsNotNone(onboarding.cached_described({"provider": "acp:cursor", "model": "grok-4.7", "base_url": None}))
                c1 = onboarding.offered(self.root, "acp:cursor", "claude-opus-5")
                self.assertEqual([o["id"] for o in c1["options"]], ["thinking", "context", "fast"])
                c2 = onboarding.offered(self.root, "acp:cursor", "gpt-5-mini")
                self.assertEqual(c2["efforts"], [])
                self.assertEqual(len(spawns), 1, f"expected 1 warm ACP probe spawn, got {len(spawns)}")

                # 2. If the warm probe dies mid-flight, next query transparently recovers with 1 respawn
                slot = onboarding._probe_slot("acp:cursor")
                slot.adapter.close()
                onboarding._OFFERED.clear()
                c3 = onboarding.offered(self.root, "acp:cursor", "claude-opus-5")
                self.assertEqual(c3["efforts"], ["medium", "high"])
                self.assertEqual(len(spawns), 2)
        finally:
            onboarding.close_probes("acp:cursor")
            onboarding._OFFERED.clear()


class AcpModelAliasResolutionTests(unittest.TestCase):
    """Regression tests for ACP adapters (e.g. claude-acp) whose session/new returns
    a concrete versioned model ID ('claude-fable-5-2[1m]') while session/resume exposes
    the family alias ('fable') with the same display name ('Fable 5.2')."""

    CLAUDE_RESUME_OPTIONS = [
        {"value": "default", "name": "Default (recommended)", "description": "Opus 5.5"},
        {"value": "opus", "name": "Opus 5.5"},
        {"value": "fable", "name": "Fable 5.2"},
        {"value": "sonnet", "name": "Sonnet 5.5"},
        {"value": "haiku", "name": "Haiku 5.5"},
        {"value": "claude-fable-5-1", "name": "Fable 5.1"},
        {"value": "claude-haiku-4-5-20251001", "name": "Haiku 4.5"},
        {"value": "claude-sonnet-5", "name": "Sonnet 5"},
        {"value": "claude-fable-5", "name": "Fable 5"},
    ]

    def test_resolve_acp_model_choice_alias_and_boundaries(self):
        from harness.model_list import resolve_acp_model_choice

        # Exact match
        self.assertEqual(resolve_acp_model_choice("claude-fable-5-1", self.CLAUDE_RESUME_OPTIONS), "claude-fable-5-1")
        # Concrete versioned ID with [1m] resolves to family alias via display name
        self.assertEqual(resolve_acp_model_choice("claude-fable-5-2[1m]", self.CLAUDE_RESUME_OPTIONS), "fable")
        self.assertEqual(resolve_acp_model_choice("claude-opus-5-5[1m]", self.CLAUDE_RESUME_OPTIONS), "opus")
        self.assertEqual(resolve_acp_model_choice("claude-sonnet-5-5", self.CLAUDE_RESUME_OPTIONS), "sonnet")
        # Context suffix stripped exact value match
        self.assertEqual(resolve_acp_model_choice("claude-sonnet-5[1m]", self.CLAUDE_RESUME_OPTIONS), "claude-sonnet-5")
        # Date-suffixed concrete ID matches display name
        self.assertEqual(resolve_acp_model_choice("claude-haiku-4-5", self.CLAUDE_RESUME_OPTIONS), "claude-haiku-4-5-20251001")
        # Must NOT match wrong version or unknown model
        self.assertIsNone(resolve_acp_model_choice("claude-fable-5-3[1m]", self.CLAUDE_RESUME_OPTIONS))
        self.assertIsNone(resolve_acp_model_choice("huge", self.CLAUDE_RESUME_OPTIONS))
        # Must NOT match ambiguous duplicate display names
        ambiguous = [
            {"value": "fable-a", "name": "Fable 5.2"},
            {"value": "fable-b", "name": "Fable 5.2"},
        ]
        self.assertIsNone(resolve_acp_model_choice("claude-fable-5-2[1m]", ambiguous))

    def test_configure_session_resolves_resume_alias_and_rejects_unknown(self):
        from concurrent.futures import Future
        from harness_external_agents.acp_runtime import configure_session

        class FakePeer:
            def __init__(self):
                self.calls = []

            def request(self, method, params):
                self.calls.append((method, params))
                fut = Future()
                fut.set_result({"configOptions": []})
                return fut

        # 1. Resumed session already on 'fable' -> matches 'claude-fable-5-2[1m]', 0 RPC calls
        peer = FakePeer()
        session = {
            "configOptions": [{
                "id": "model",
                "category": "model",
                "type": "select",
                "currentValue": "fable",
                "options": self.CLAUDE_RESUME_OPTIONS,
            }]
        }
        configure_session(peer, "s1", session, agent="acp:claude-acp", model="claude-fable-5-2[1m]")
        self.assertEqual(peer.calls, [])

        # 2. Session on 'opus' -> switches to 'fable' via session/set_config_option
        peer2 = FakePeer()
        session2 = {
            "configOptions": [{
                "id": "model",
                "category": "model",
                "type": "select",
                "currentValue": "opus",
                "options": self.CLAUDE_RESUME_OPTIONS,
            }]
        }
        configure_session(peer2, "s2", session2, agent="acp:claude-acp", model="claude-fable-5-2[1m]")
        self.assertEqual(
            peer2.calls,
            [("session/set_config_option", {"sessionId": "s2", "configId": "model", "value": "fable"})],
        )

        # 3. Unoffered version still fails loudly
        peer3 = FakePeer()
        with self.assertRaisesRegex(ValueError, "acp:claude-acp offers no model 'claude-fable-5-3\\[1m\\]'"):
            configure_session(peer3, "s3", session, agent="acp:claude-acp", model="claude-fable-5-3[1m]")

    def test_onboarding_tryout_accepts_resolved_alias(self):
        from unittest.mock import patch
        from harness import onboarding

        declared_models = [
            {"id": row["value"], "name": row["name"]}
            for row in self.CLAUDE_RESUME_OPTIONS
        ]
        found = {"models": declared_models, "current": "fable", "efforts": ["high"]}
        with patch.object(onboarding, "prepare_agent", lambda *_a, **_kw: None), \
             patch.object(onboarding, "_acp_adapter_factory", lambda _p: object()), \
             patch.object(onboarding, "_declared", lambda _p, _m: found), \
             patch.object(onboarding, "_cache_offered", lambda *_a, **_kw: None):
            out = onboarding.tryout(Path("."), {"provider": "acp:claude-acp", "model": "claude-fable-5-2[1m]"})
            self.assertEqual(out["reply"], "ok")
            with self.assertRaises(onboarding.Problem):
                onboarding.tryout(Path("."), {"provider": "acp:claude-acp", "model": "claude-fable-5-3[1m]"})


if __name__ == "__main__":
    unittest.main()
