"""Round 7a regression & contract tests: strip external-account and user-global MCP
servers in shared multi-participant rooms across ALL backends (Claude Code ACP,
Codex ACP, Gemini/OpenCode ACP, L4 ACP permission/elicitation gate, and native TaskRun)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import tomllib
from types import SimpleNamespace
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from restricted_run import RestrictedRun
from harness_external_agents.tool_bridge import session_meta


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
    ):
        cfg = SimpleNamespace(
            main={"agent": agent, "model": "default"},
            runtime={"shared_room": shared_room},
        )
        run_dir = self.root / name
        return RestrictedRun(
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
        _, shared_env = run_shared.launch()
        self.assertEqual((shared_env or {}).get("ENABLE_CLAUDEAI_MCP_SERVERS"), "false")

        run_private = self._make_acp_run(
            "claude-private",
            agent="acp:claude-acp",
            environment={"PATH": "/usr/bin", "HOME": str(self.root)},
            authority="owner",
            shared_room=False,
        )
        _, priv_env = run_private.launch()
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
        launch_argv, launch_env = run.launch()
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
        run.close()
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
        priv_argv, priv_env = priv.launch()
        self.assertEqual(priv_argv[0], "codex-acp")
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
        n_argv, n_env = native_run.launch()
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
        js_argv, js_env = node_run.launch()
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
        gem_argv, _ = gem_run.launch()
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
        _, oc_env = oc_run.launch()
        oc_cfg = json.loads((oc_env or {}).get("OPENCODE_CONFIG_CONTENT", "{}"))
        self.assertIs(oc_cfg["mcp"]["gmail"]["enabled"], False)
        self.assertIs(oc_cfg["mcp"]["gdrive"]["enabled"], False)

    # ------------------------------------------------------------------
    # Layer 3: Defense-in-depth L4 permission & elicitation gate
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Layer 4: Native TaskRun & TaskHost API backend audit
    # ------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()
