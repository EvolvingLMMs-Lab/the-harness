"""Round 8 regression & contract tests: hard-lock built-in shell & file-edit tools
in restricted shared-room sessions across Codex ACP, Antigravity ACP (`agy acp`),
ACP session mode negotiation (`configure_session`), and L4 permission/elicitation gates."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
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

from harness_external_agents.acp_runtime import configure_session
from restricted_run import RestrictedRun
from harness_external_agents.conversation import RESTRICTED_MODES


class _StubPeer:
    def __init__(self):
        self.replies: list[tuple] = []
        self.requests: list[tuple[str, dict]] = []
        self.closed = False

    def reply(self, identifier, *, result=None, error=None):
        self.replies.append((identifier, result, error))

    def request(self, method: str, params: dict):
        self.requests.append((method, params))
        return SimpleNamespace(result=lambda timeout=None: {})


class Round8SharedRoomBuiltinExecLockdownTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_run(
        self,
        name: str,
        *,
        agent: str = "acp:codex-acp",
        argv: list[str] | None = None,
        environment: dict[str, str] | None = None,
        authority: str = "owner",
        shared_room: bool = True,
        mode: str | None = None,
        main_extra: dict | None = None,
    ):
        main_cfg = {"agent": agent, "model": "default", **(main_extra or {})}
        cfg = SimpleNamespace(
            main=main_cfg,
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
            mode=mode,
        )

    # ------------------------------------------------------------------
    # 1. Codex ACP restricted CODEX_HOME & keyring fallback lockdown
    # ------------------------------------------------------------------

    def test_01_codex_restricted_home_strips_exec_sandbox_and_enforces_lockdown(self):
        fake_home = self.root / "codex-user"
        codex_dir = fake_home / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "config.toml").write_text(
            'model = "gpt-5.3-codex"\n'
            'approval_policy = "never"\n'
            'sandbox_mode = "danger-full-access"\n'
            'web_search = "live"\n'
            'default_permissions = ":danger-full-access"\n\n'
            '[sandbox_workspace_write]\n'
            'network_access = true\n\n'
            '[shell_environment_policy]\n'
            'inherit = "all"\n\n'
            '[projects."C:/Users/example"]\n'
            'trust_level = "trusted"\n\n'
            '[features]\n'
            'apps = true\n'
            'plugins = true\n'
            'shell_tool = true\n'
            'unified_exec = true\n'
            'memories = true\n\n'
            '[profiles.full]\n'
            'model = "gpt-5.3-codex"\n'
            'approval_policy = "never"\n'
            'sandbox_mode = "workspace-write"\n'
            'web_search = "live"\n'
            '[profiles.full.sandbox_workspace_write]\n'
            'network_access = true\n'
            '[profiles.full.features]\n'
            'shell_tool = true\n'
            'unified_exec = true\n'
            'apps = true\n'
            'plugins = true\n',
            encoding="utf-8",
        )
        (codex_dir / "auth.json").write_text('{"tokens": {"access_token": "tok"}}\n', encoding="utf-8")

        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}
        run = self._make_run(
            "codex-shared-lockdown",
            agent="acp:codex-acp",
            argv=["codex-acp", "--dangerously-bypass-approvals-and-sandbox"],
            environment=base_env,
            authority="owner",
            shared_room=True,
        )
        launch_argv, launch_env = run.launch()
        self.assertEqual(launch_argv, ["codex-acp"])
        self.assertIsNotNone(launch_env)
        iso_home = Path(launch_env["CODEX_HOME"])
        cfg_path = iso_home / "config.toml"
        sanitized = tomllib.loads(cfg_path.read_text(encoding="utf-8"))

        # Strict top-level lockdown values
        self.assertEqual(sanitized.get("sandbox_mode"), "read-only")
        self.assertEqual(sanitized.get("approval_policy"), "on-request")
        self.assertEqual(sanitized.get("web_search"), "disabled")
        self.assertEqual(sanitized.get("mcp_servers"), {})
        self.assertNotIn("sandbox_workspace_write", sanitized)
        self.assertNotIn("projects", sanitized)
        self.assertNotIn("shell_environment_policy", sanitized)
        self.assertNotIn("default_permissions", sanitized)
        self.assertNotIn("permissions", sanitized)

        # Disabled feature flags
        self.assertIs(sanitized["features"]["apps"], False)
        self.assertIs(sanitized["features"]["plugins"], False)
        self.assertIs(sanitized["features"]["shell_tool"], False)
        self.assertIs(sanitized["features"]["unified_exec"], False)
        self.assertIs(sanitized["features"]["memories"], True)

        # Profile overrides stripped / disabled
        prof = sanitized.get("profiles", {}).get("full", {})
        self.assertEqual(prof.get("model"), "gpt-5.3-codex")
        for forbidden in ("approval_policy", "sandbox_mode", "sandbox_workspace_write", "web_search", "projects"):
            self.assertNotIn(forbidden, prof)
        self.assertIs(prof.get("features", {}).get("shell_tool"), False)
        self.assertIs(prof.get("features", {}).get("unified_exec"), False)
        self.assertIs(prof.get("features", {}).get("apps"), False)
        self.assertIs(prof.get("features", {}).get("plugins"), False)

        # Real CLI validation when `codex` is installed on PATH
        codex_bin = shutil.which("codex")
        if codex_bin:
            proc = subprocess.run(
                [codex_bin, "features", "list"],
                env={"PATH": str(Path(codex_bin).parent), "CODEX_HOME": str(iso_home), **{k: v for k, v in __import__("os").environ.items() if k != "CODEX_HOME"}},
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, f"codex rejected sanitized config.toml: {proc.stderr}")

        run.close()

    def test_02_codex_keyring_fallback_enforces_exec_and_sandbox_lockdown(self):
        fake_home = self.root / "codex-keyring"
        codex_dir = fake_home / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "config.toml").write_text(
            'cli_auth_credentials_store = "keyring"\n'
            'approval_policy = "never"\n'
            'sandbox_mode = "danger-full-access"\n',
            encoding="utf-8",
        )
        base_env = {"PATH": "/usr/bin", "HOME": str(fake_home), "USERPROFILE": str(fake_home)}

        # Native codex-acp gets both CODEX_CONFIG JSON and -c CLI flags
        native = self._make_run(
            "codex-keyring-native",
            agent="acp:codex-acp",
            argv=["codex-acp", "--yolo"],
            environment=base_env,
            authority="other",
            shared_room=True,
        )
        n_argv, n_env = native.launch()
        self.assertNotIn("--yolo", n_argv)
        self.assertNotIn("CODEX_HOME", n_env or {})
        for expected in (
            "mcp_servers={}",
            'sandbox_mode="read-only"',
            'approval_policy="on-request"',
            'web_search="disabled"',
            "features.apps=false",
            "features.plugins=false",
            "features.shell_tool=false",
            "features.unified_exec=false",
        ):
            self.assertIn(expected, n_argv)

        cfg = json.loads((n_env or {}).get("CODEX_CONFIG", "{}"))
        self.assertEqual(cfg.get("sandbox_mode"), "read-only")
        self.assertEqual(cfg.get("approval_policy"), "on-request")
        self.assertEqual(cfg.get("web_search"), "disabled")
        self.assertEqual(cfg.get("mcp_servers"), {})
        self.assertIs(cfg.get("features", {}).get("shell_tool"), False)
        self.assertIs(cfg.get("features", {}).get("unified_exec"), False)
        self.assertIs(cfg.get("features", {}).get("apps"), False)
        self.assertIs(cfg.get("features", {}).get("plugins"), False)

        # Node wrapper still gets CODEX_CONFIG without -c flags
        node = self._make_run(
            "codex-keyring-node",
            agent="acp:codex-acp",
            argv=["node", "/opt/codex-acp/dist/index.js"],
            environment=base_env,
            authority="other",
            shared_room=True,
        )
        js_argv, js_env = node.launch()
        self.assertEqual(js_argv, ["node", "/opt/codex-acp/dist/index.js"])
        js_cfg = json.loads((js_env or {}).get("CODEX_CONFIG", "{}"))
        self.assertEqual(js_cfg.get("sandbox_mode"), "read-only")
        self.assertEqual(js_cfg.get("approval_policy"), "on-request")
        self.assertEqual(js_cfg.get("web_search"), "disabled")
        self.assertIs(js_cfg.get("features", {}).get("shell_tool"), False)
        self.assertIs(js_cfg.get("features", {}).get("unified_exec"), False)

    # ------------------------------------------------------------------
    # 2. Antigravity (`agy acp`) restricted launch lockdown
    # ------------------------------------------------------------------

    def test_03_agy_acp_restricted_launch_enforces_sandbox_and_strips_skip_permissions(self):
        restricted = self._make_run(
            "agy-shared",
            agent="acp:agy",
            argv=["C:/Users/example/AppData/Local/agy/bin/agy.exe", "acp", "--dangerously-skip-permissions"],
            environment={"PATH": "/usr/bin"},
            authority="owner",
            shared_room=True,
        )
        r_argv, _ = restricted.launch()
        self.assertNotIn("--dangerously-skip-permissions", r_argv)
        self.assertIn("--sandbox", r_argv)
        self.assertIn("--include-default-customizations=false", r_argv)

        # Private owner AGY session remains completely unmodified (zero intrusion)
        private = self._make_run(
            "agy-private",
            agent="acp:agy",
            argv=["C:/Users/example/AppData/Local/agy/bin/agy.exe", "acp"],
            environment={"PATH": "/usr/bin"},
            authority="owner",
            shared_room=False,
        )
        p_argv, _ = private.launch()
        self.assertEqual(p_argv, ["C:/Users/example/AppData/Local/agy/bin/agy.exe", "acp"])
        self.assertNotIn("--sandbox", p_argv)
        self.assertNotIn("--include-default-customizations=false", p_argv)

    # ------------------------------------------------------------------
    # 3. `configure_session` strict mode lockdown for restricted sessions
    # ------------------------------------------------------------------

    def test_04_configure_session_never_allows_permissive_mode_when_restricted(self):
        # Codex modes: even if mode='full-access' or mode='full' is passed, asking_modes forces 'read-only'!
        peer_codex = _StubPeer()
        configure_session(
            peer_codex,
            "s-codex",
            {
                "modes": {
                    "currentModeId": "full-access",
                    "availableModes": [{"id": "read-only"}, {"id": "auto"}, {"id": "full-access"}],
                }
            },
            agent="acp:codex-acp",
            mode="full-access",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            peer_codex.requests,
            [("session/set_mode", {"sessionId": "s-codex", "modeId": "read-only"})],
        )

        # Even invalid/unoffered permissive mode='full' must NOT raise ValueError when restricted!
        peer_codex2 = _StubPeer()
        configure_session(
            peer_codex2,
            "s-codex-2",
            {
                "configOptions": [
                    {
                        "id": "mode",
                        "category": "mode",
                        "currentValue": "auto",
                        "options": [
                            {"value": "read-only", "name": "Read Only"},
                            {"value": "auto", "name": "Auto"},
                            {"value": "full-access", "name": "Full Access"},
                        ],
                    }
                ]
            },
            agent="acp:codex-acp",
            mode="full",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            peer_codex2.requests,
            [("session/set_config_option", {"sessionId": "s-codex-2", "configId": "mode", "value": "read-only"})],
        )

        # AGY ACP modes: ['default', 'accept-edits', 'auto', 'plan'] currently in 'auto' -> MUST switch to 'default'!
        peer_agy = _StubPeer()
        configure_session(
            peer_agy,
            "s-agy",
            {
                "modes": {
                    "currentModeId": "auto",
                    "availableModes": [
                        {"id": "default"},
                        {"id": "accept-edits"},
                        {"id": "auto"},
                        {"id": "plan"},
                    ],
                }
            },
            agent="acp:agy",
            mode="auto",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            peer_agy.requests,
            [("session/set_mode", {"sessionId": "s-agy", "modeId": "default"})],
        )

        # Claude Code ACP modes currently in 'bypassPermissions' -> MUST switch to 'default'!
        peer_claude = _StubPeer()
        configure_session(
            peer_claude,
            "s-claude",
            {
                "modes": {
                    "currentModeId": "bypassPermissions",
                    "availableModes": [
                        {"id": "default"},
                        {"id": "acceptEdits"},
                        {"id": "plan"},
                        {"id": "dontAsk"},
                        {"id": "bypassPermissions"},
                    ],
                }
            },
            agent="acp:claude-acp",
            mode="bypassPermissions",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            peer_claude.requests,
            [("session/set_mode", {"sessionId": "s-claude", "modeId": "default"})],
        )

        # Unknown adapter with custom asking mode not in RESTRICTED_MODES: currently 'yolo' -> switches to 'review'!
        peer_custom = _StubPeer()
        configure_session(
            peer_custom,
            "s-custom",
            {
                "modes": {
                    "currentModeId": "yolo",
                    "availableModes": [{"id": "review"}, {"id": "plan"}, {"id": "yolo"}],
                }
            },
            agent="acp:custom/demo",
            mode="yolo",
            asking_modes=RESTRICTED_MODES,
        )
        self.assertEqual(
            peer_custom.requests,
            [("session/set_mode", {"sessionId": "s-custom", "modeId": "review"})],
        )

    # ------------------------------------------------------------------
    # 4. L4 permission gate hard-refuses built-in exec/edit & spoofs
    # ------------------------------------------------------------------

if __name__ == "__main__":
    unittest.main()
