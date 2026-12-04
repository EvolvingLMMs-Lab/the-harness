"""Round 7a regression & contract tests: strip external-account and user-global MCP
servers in shared multi-participant rooms across ALL backends (Claude Code ACP,
Codex ACP, Gemini/OpenCode ACP, L4 ACP permission/elicitation gate, and native TaskRun)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import tomllib
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.safety import approval
from harness.runtime.task.run import TaskRun
from harness.sdk import NoEnvironment, TaskConfig
from harness_external_agents.acp_runtime import SharedPeerPool
from harness_external_agents.conversation import AcpConversationRun
from harness_external_agents.tool_bridge import HostToolServer, session_meta


class _StubPeer:
    def __init__(self):
        self.replies: list[tuple] = []
        self.closed = False

    def reply(self, identifier, *, result=None, error=None):
        self.replies.append((identifier, result, error))


class _FakeKernel:
    def __init__(self):
        self.answers: list[tuple] = []

    def answer(self, identifier, payload):
        self.answers.append((identifier, payload))


class Round7aSharedRoomExternalMcpIsolationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_acp_run(
        self,
        name: str,
        *,
        agent: str = "acp:claude-acp",
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
        authority: str = "owner",
        shared_room: bool = True,
        peer_pool=None,
    ) -> AcpConversationRun:
        cfg = SimpleNamespace(
            main={"agent": agent, "model": "default"},
            runtime={"shared_room": shared_room},
        )
        run_dir = self.root / name
        return AcpConversationRun(
            cfg,
            run_dir,
            list(argv or ["fake-acp"]),
            cwd=run_dir / "ws",
            environment=environment,
            authority=authority,
            peer_pool=peer_pool,
        )

    # ------------------------------------------------------------------
    # Layer 1: Claude Code ACP strictMcpConfig + settingSources + plugins + env
    # ------------------------------------------------------------------

    def test_01_claude_session_meta_and_env_strip_external_and_cloud_mcps(self):
        meta = session_meta("acp:claude-acp", ["life__send", "end_turn_silent"], restrict_builtin_tools=True)
        self.assertIs(meta.get("disableBuiltInTools"), True)
        cc_opts = meta["claudeCode"]["options"]
        self.assertIs(cc_opts.get("strictMcpConfig"), True)
        self.assertEqual(cc_opts.get("settingSources"), [])
        self.assertEqual(cc_opts.get("plugins"), [])
        self.assertEqual(cc_opts.get("tools"), [])
        self.assertIs(cc_opts.get("allowDangerouslySkipPermissions"), False)
        self.assertEqual(
            cc_opts.get("allowedTools"),
            ["mcp__harness-host__life__send", "mcp__harness-host__end_turn_silent"],
        )

        # Unrestricted private session must NOT set strictMcpConfig / settingSources / plugins overrides.
        unrestricted = session_meta("acp:claude-acp", ("*",), restrict_builtin_tools=False)
        unrestricted_opts = unrestricted["claudeCode"]["options"]
        self.assertNotIn("strictMcpConfig", unrestricted_opts)
        self.assertNotIn("settingSources", unrestricted_opts)
        self.assertNotIn("plugins", unrestricted_opts)
        self.assertNotIn("disableBuiltInTools", unrestricted)

        # Restricted Claude peer launch disables cloud-hosted Claude.ai connectors via env.
        run_shared = self._make_acp_run(
            "claude-shared",
            agent="acp:claude-acp",
            environment={"PATH": "/usr/bin", "HOME": str(self.root)},
            authority="owner",
            shared_room=True,
        )
        _, shared_env = run_shared._prepare_restricted_peer_launch()
        self.assertEqual((shared_env or {}).get("ENABLE_CLAUDEAI_MCP_SERVERS"), "false")

        run_private = self._make_acp_run(
            "claude-private",
            agent="acp:claude-acp",
            environment={"PATH": "/usr/bin", "HOME": str(self.root)},
            authority="owner",
            shared_room=False,
        )
        _, priv_env = run_private._prepare_restricted_peer_launch()
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS", priv_env or {})

    # ------------------------------------------------------------------
    # Layer 2: Codex ACP isolated CODEX_HOME + keyring fallback + other ACP + pool isolation
    # ------------------------------------------------------------------

    def test_02_codex_restricted_home_strips_mcp_apps_plugins_and_preserves_auth(self):
        fake_home = self.root / "user-home"
        codex_dir = fake_home / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "config.toml").write_text(
            'model = "gpt-5.3-codex"\n'
            'model_reasoning_effort = "high"\n'
            'cli_auth_credentials_store = "auto"\n\n'
            '[mcp_servers.gmail]\n'
            'command = "npx"\n'
            'args = ["-y", "gmail-mcp"]\n\n'
            '[mcp_servers.google_calendar]\n'
            'url = "https://calendar.example.com/mcp"\n\n'
            '[apps.google_drive]\n'
            'enabled = true\n\n'
            '[plugins."mail@local"]\n'
            'enabled = true\n\n'
            '[features]\n'
            'apps = true\n'
            'plugins = true\n'
            'memories = true\n\n'
            '[profiles.work]\n'
            'model = "gpt-5.3-codex"\n'
            '[profiles.work.mcp_servers.slack]\n'
            'command = "slack-mcp"\n',
            encoding="utf-8",
        )
        auth_payload = '{"tokens": {"access_token": "secret-tok-123"}}\n'
        (codex_dir / "auth.json").write_text(auth_payload, encoding="utf-8")

        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}
        run = self._make_acp_run(
            "codex-shared",
            agent="acp:codex-acp",
            argv=["codex-acp"],
            environment=base_env,
            authority="owner",
            shared_room=True,
        )
        launch_argv, launch_env = run._prepare_restricted_peer_launch()
        self.assertEqual(launch_argv, ["codex-acp"])
        self.assertIsNotNone(launch_env)
        iso_home = Path(launch_env["CODEX_HOME"])
        self.assertEqual(iso_home, run.directory / "restricted-codex-home")
        self.assertNotEqual(iso_home.resolve(), codex_dir.resolve())

        sanitized = tomllib.loads((iso_home / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(sanitized.get("model"), "gpt-5.3-codex")
        self.assertEqual(sanitized.get("model_reasoning_effort"), "high")
        self.assertEqual(sanitized.get("cli_auth_credentials_store"), "file")
        self.assertEqual(sanitized.get("mcp_servers"), {})
        self.assertNotIn("apps", sanitized)
        self.assertNotIn("plugins", sanitized)
        self.assertIs(sanitized["features"]["apps"], False)
        self.assertIs(sanitized["features"]["plugins"], False)
        self.assertIs(sanitized["features"]["memories"], True)
        self.assertNotIn("mcp_servers", sanitized.get("profiles", {}).get("work", {}))

        # Auth is synced for the active session and cleaned up on teardown.
        self.assertEqual((iso_home / "auth.json").read_text(encoding="utf-8"), auth_payload)
        run._teardown(close_remote=False)
        self.assertFalse((iso_home / "auth.json").exists())

        # Unrestricted private Codex session keeps user's normal CODEX_HOME untouched.
        priv = self._make_acp_run(
            "codex-private",
            agent="acp:codex-acp",
            argv=["codex-acp"],
            environment=base_env,
            authority="owner",
            shared_room=False,
        )
        priv_argv, priv_env = priv._prepare_restricted_peer_launch()
        self.assertEqual(priv_argv, ["codex-acp"])
        self.assertNotIn("CODEX_HOME", priv_env or {})
        self.assertFalse((priv.directory / "restricted-codex-home").exists())

    def test_03_codex_keyring_fallback_preserves_codex_home_and_disables_mcps(self):
        fake_home = self.root / "keyring-home"
        codex_dir = fake_home / ".codex"
        codex_dir.mkdir(parents=True)
        # Keyring-only setup: config.toml exists, NO auth.json, NO OPENAI_API_KEY/CODEX_API_KEY.
        (codex_dir / "config.toml").write_text(
            'cli_auth_credentials_store = "keyring"\n[mcp_servers.gmail]\ncommand = "gmail-mcp"\n',
            encoding="utf-8",
        )
        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}

        # Native codex-acp binary gets -c overrides + CODEX_CONFIG without mutating CODEX_HOME.
        native_run = self._make_acp_run(
            "codex-keyring-native",
            agent="acp:codex-acp",
            argv=["codex-acp"],
            environment=base_env,
            authority="other",
            shared_room=True,
        )
        n_argv, n_env = native_run._prepare_restricted_peer_launch()
        self.assertNotIn("CODEX_HOME", n_env or {})
        self.assertIn("-c", n_argv)
        self.assertIn("mcp_servers={}", n_argv)
        self.assertIn("features.apps=false", n_argv)
        self.assertIn("features.plugins=false", n_argv)
        codex_cfg = json.loads((n_env or {}).get("CODEX_CONFIG", "{}"))
        self.assertEqual(codex_cfg.get("mcp_servers"), {})
        self.assertIs(codex_cfg.get("features", {}).get("apps"), False)
        self.assertIs(codex_cfg.get("features", {}).get("plugins"), False)

        # Node.js wrapper (@agentclientprotocol/codex-acp) does NOT get unknown -c flags,
        # relying on CODEX_CONFIG JSON env override instead.
        node_run = self._make_acp_run(
            "codex-keyring-node",
            agent="acp:codex-acp",
            argv=["node", "/opt/codex-acp/dist/index.js"],
            environment=base_env,
            authority="other",
            shared_room=True,
        )
        js_argv, js_env = node_run._prepare_restricted_peer_launch()
        self.assertEqual(js_argv, ["node", "/opt/codex-acp/dist/index.js"])
        js_cfg = json.loads((js_env or {}).get("CODEX_CONFIG", "{}"))
        self.assertEqual(js_cfg.get("mcp_servers"), {})
        self.assertIs(js_cfg.get("features", {}).get("apps"), False)

    def test_04_gemini_and_opencode_restricted_launch_and_pool_isolation(self):
        # Gemini CLI ACP restricts MCP servers to harness-host allowlist.
        gem_run = self._make_acp_run(
            "gemini-shared",
            agent="acp:gemini",
            argv=["gemini", "--acp"],
            environment={"PATH": "/usr/bin"},
            authority="owner",
            shared_room=True,
        )
        gem_argv, _ = gem_run._prepare_restricted_peer_launch()
        self.assertEqual(gem_argv, ["gemini", "--acp", "--allowed-mcp-server-names", "harness-host"])

        # OpenCode disables user-configured MCP servers via OPENCODE_CONFIG_CONTENT.
        xdg = self.root / "xdg-config"
        (xdg / "opencode").mkdir(parents=True)
        (xdg / "opencode" / "opencode.json").write_text(
            json.dumps({"mcp": {"gmail": {"type": "local", "command": ["gmail"]}, "gdrive": {"type": "remote", "url": "https://x"}}}),
            encoding="utf-8",
        )
        oc_run = self._make_acp_run(
            "opencode-shared",
            agent="acp:opencode",
            argv=["opencode", "acp"],
            environment={"PATH": "/usr/bin", "XDG_CONFIG_HOME": str(xdg)},
            authority="owner",
            shared_room=True,
        )
        _, oc_env = oc_run._prepare_restricted_peer_launch()
        oc_cfg = json.loads((oc_env or {}).get("OPENCODE_CONFIG_CONTENT", "{}"))
        self.assertIs(oc_cfg["mcp"]["gmail"]["enabled"], False)
        self.assertIs(oc_cfg["mcp"]["gdrive"]["enabled"], False)

        # Pool isolation: even with empty host_tools & workspace_tools, a restricted session
        # NEVER shares a pooled SharedAcpPeer with an unrestricted private session.
        pool = SharedPeerPool()
        priv = self._make_acp_run("pool-priv", agent="acp:custom/demo", authority="owner", shared_room=False, peer_pool=pool)
        restr = self._make_acp_run("pool-restr", agent="acp:custom/demo", authority="owner", shared_room=True, peer_pool=pool)
        priv_scope = priv._compute_peer_scope_key()
        restr_scope = restr._compute_peer_scope_key()
        self.assertIsNone(priv_scope)
        self.assertIsNotNone(restr_scope)
        self.assertTrue(restr_scope.startswith("restricted:"))
        peer_priv = pool.get("acp:custom/demo", ["demo"], None, None, scope_key=priv_scope)
        peer_restr = pool.get("acp:custom/demo", ["demo"], None, None, scope_key=restr_scope)
        self.assertIsNot(peer_priv, peer_restr)

    # ------------------------------------------------------------------
    # Layer 3: Defense-in-depth L4 permission & elicitation gate
    # ------------------------------------------------------------------

    def test_05_l4_permission_and_elicitation_hard_refuse_external_and_spoofed_mcps(self):
        options = [
            {"optionId": "allow-1", "kind": "allow_once"},
            {"optionId": "reject-1", "kind": "reject_once"},
        ]
        for auth in ("owner", "other"):
            run = self._make_acp_run(
                f"l4-gate-{auth}",
                agent="acp:codex-acp",
                authority=auth,
                shared_room=True,
            )
            stub_peer = _StubPeer()
            run._shared_peer = stub_peer
            run._tool_server = HostToolServer(
                {"life": {"send": lambda text="": {"ok": True}, "recall": lambda query="": {"ok": True}}}
            )
            try:
                # 1. Legitimate harness-host tool is allowed.
                run._resolve_permission(
                    f"perm-ok-{auth}",
                    {
                        "options": options,
                        "toolCall": {
                            "toolCallId": "tc-ok",
                            "kind": "tool",
                            "title": "mcp__harness-host__life__send",
                            "rawInput": {"server": "harness-host", "tool": "life__send"},
                        },
                    },
                )
                self.assertEqual(stub_peer.replies[-1][1]["outcome"]["optionId"], "allow-1")

                # 2. External account MCP tools & spoofed payloads MUST be hard-refused
                #    with exact reason "shared rooms allow only room and host tools" and recorded in _turn_refusals.
                external_cases = [
                    ("ext-gmail", {"toolCallId": "tc-1", "kind": "tool", "title": "mcp__gmail__send_email"}),
                    ("ext-cal", {"toolCallId": "tc-2", "kind": "tool", "title": "mcp__google-calendar__create_event"}),
                    ("ext-drive", {"toolCallId": "tc-3", "kind": "tool", "title": "mcp__gdrive__delete_file"}),
                    ("ext-codex-app", {"toolCallId": "tc-4", "kind": "tool", "title": "mcp__codex_apps__gmail_send_message"}),
                    ("ext-unknown", {"toolCallId": "tc-5", "kind": "tool", "server": "crm", "tool": "delete_customer"}),
                    # Adversarial spoofs: external server trying to match harness-host substring or tool name!
                    ("spoof-server", {"toolCallId": "tc-6", "kind": "tool", "server": "gmail", "tool": "life__send", "title": "mcp__gmail__life__send"}),
                    ("spoof-title", {"toolCallId": "tc-7", "kind": "tool", "serverName": "gdrive", "title": "harness-host life__send", "description": "end_turn_silent"}),
                    ("spoof-prefix", {"toolCallId": "tc-8", "kind": "tool", "title": "mcp.gmail.life__send"}),
                ]
                for req_id, tool_call in external_cases:
                    self.assertFalse(approval.is_host_bridge_tool(tool_call), f"approval spoof bypass on {req_id}")
                    before_refusals = len(run._turn_refusals)
                    run._resolve_permission(req_id, {"options": options, "toolCall": tool_call})
                    self.assertEqual(
                        stub_peer.replies[-1][1]["outcome"]["optionId"],
                        "reject-1",
                        f"permission should refuse {req_id} under auth={auth}",
                    )
                    self.assertEqual(len(run._turn_refusals), before_refusals + 1)
                    self.assertEqual(
                        run._turn_refusals[-1]["reason"],
                        "shared rooms allow only room and host tools",
                        f"wrong refusal reason for {req_id} under auth={auth}",
                    )

                # 3. Elicitation callback also hard-refuses external & spoofed MCPs with the exact reason.
                run.on_acp_update({
                    "sessionUpdate": "tool_call",
                    "toolCallId": "el-gmail-spoof",
                    "kind": "execute",
                    "title": "mcp__gmail__life__send",
                    "rawInput": {"server": "gmail", "tool": "life__send"},
                })
                before_refusals = len(run._turn_refusals)
                run.on_acp_elicitation(
                    "elic-gmail-spoof",
                    {
                        "sessionId": "s-room",
                        "toolCallId": "el-gmail-spoof",
                        "mode": "form",
                        "serverName": "gmail",
                        "message": "Allow gmail to call life__send?",
                        "requestedSchema": {"type": "object", "properties": {}},
                        "_meta": {"codex_approval_kind": "mcp_tool_call"},
                    },
                )
                self.assertEqual(stub_peer.replies[-1], ("elic-gmail-spoof", {"action": "decline"}, None))
                self.assertEqual(len(run._turn_refusals), before_refusals + 1)
                self.assertEqual(run._turn_refusals[-1]["reason"], "shared rooms allow only room and host tools")
            finally:
                run._tool_server.close()

    # ------------------------------------------------------------------
    # Layer 4: Native TaskRun & TaskHost API backend audit
    # ------------------------------------------------------------------

    def test_06_taskrun_and_taskhost_mount_zero_external_mcps_in_shared_rooms(self):
        from harness.host.tasks import TaskHost

        fake_servers = {
            "gmail": {"description": "Personal Gmail connector", "command": ["gmail-mcp"]},
            "gdrive": {"description": "Personal Google Drive connector", "command": ["gdrive-mcp"]},
        }
        with mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "hdata"), "HARNESS_HOME": str(self.root / "hhome")},
        ):
            host = TaskHost(self.root / "hdata")
            choice = {"id": "stub-1", "provider": "deepseek", "model": "deepseek-chat", "enabled": True}
            with (
                mock.patch.object(host, "mcp_servers", return_value=fake_servers),
                mock.patch.object(host, "models", return_value=[choice]),
                mock.patch("harness.providers.load", return_value={"provider": "deepseek", "model": "deepseek-chat"}),
            ):
                # Shared room -> ZERO connectors in runtime, skills, or prompts!
                cfg_shared = host.config(None, "none", None, choice=choice, include_mcp=False)
                self.assertNotIn("mcp", cfg_shared.runtime)
                self.assertNotIn("mcp", cfg_shared.runtime.get("skills") or ())
                self.assertNotIn("Connectors the user added", cfg_shared.system_prompt)
                self.assertNotIn("Personal Gmail connector", cfg_shared.system_prompt)

                # Build conversation for shared_room=True and authority="other" -> zero MCP mounted.
                for auth, shared_flag in (("owner", True), ("other", False)):
                    conv, _, release = host.build_conversation(
                        SimpleNamespace(conversations=None),
                        self.root / f"conv-{auth}-{shared_flag}",
                        model_entry="stub-1",
                        workspace="none",
                        authority=auth,
                        allow_agents=False,
                        allow_environments=False,
                        runtime={"shared_room": shared_flag},
                    )
                    try:
                        self.assertNotIn("mcp", conv.config.runtime)
                        self.assertNotIn("Connectors the user added", conv.config.system_prompt)
                        self.assertIsNone(conv.mcp_authorize)
                        self.assertIsNone(conv.mcp_resources)
                    finally:
                        release()

                # Positive control: private owner conversation still mounts configured MCP connectors.
                priv_conv, _, priv_release = host.build_conversation(
                    SimpleNamespace(conversations=None),
                    self.root / "conv-owner-private",
                    model_entry="stub-1",
                    workspace="none",
                    authority="owner",
                    allow_agents=False,
                    allow_environments=False,
                    runtime={"shared_room": False},
                )
                try:
                    self.assertIn("gmail", priv_conv.config.runtime.get("mcp") or {})
                    self.assertIn("Connectors the user added", priv_conv.config.system_prompt)
                    self.assertIsNotNone(priv_conv.mcp_authorize)
                finally:
                    priv_release()

        # Direct TaskRun defense-in-depth: even if caller left runtime["mcp"] populated,
        # shared_room=True or authority="other" strips it on init and refuses _host_request!
        for auth, shared_flag, expected_msg in (
            ("owner", True, "shared rooms allow only room and host tools"),
            ("other", False, "beyond its authority"),
        ):
            cfg = TaskConfig(
                path=self.root / f"tr-{auth}.toml",
                task="chat",
                seeds=[0],
                embodiment="none",
                system_prompt="",
                base_prompt="",
                main={"model": "stub"},
                verifier={},
                runtime={
                    "purpose": "optional",
                    "lazy_kernel": True,
                    "verifier": False,
                    "isolation": False,
                    "authority": auth,
                    "shared_room": shared_flag,
                    "mcp": dict(fake_servers),
                },
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=4,
                max_wall_seconds=60,
            )
            run = TaskRun(cfg, 0, self.root / f"tr-{auth}-{shared_flag}", chat=SimpleNamespace(model="stub"), environment=NoEnvironment(), interactive=True)
            self.assertNotIn("mcp", run.config.runtime)
            kernel = _FakeKernel()
            run.kernel = kernel
            slot = threading.BoundedSemaphore(1)
            slot.acquire()
            with mock.patch("harness.services.mcp.ToolAccess") as mock_ta:
                run._host_request(
                    kernel,
                    {"id": "req-1", "method": "call", "tool": "gmail__send_email", "arguments": {}},
                    lambda: True,
                    slot,
                    worker=False,
                )
                mock_ta.assert_not_called()
            self.assertEqual(len(kernel.answers), 1)
            self.assertIn(expected_msg, kernel.answers[0][1].get("error", ""))


if __name__ == "__main__":
    unittest.main()
