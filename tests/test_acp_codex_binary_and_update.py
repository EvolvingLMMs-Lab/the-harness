"""Regression and contract tests for:
1. Preferring a newer locally installed `codex` CLI via `CODEX_PATH` for `codex-acp`
   launches (without downgrading newer bundled `@openai/codex` or breaking standalone installs).
2. First-class ACP Registry adapter upgrades (`registry.upgrade`, `host.agent_update`,
   `connectors.agent_update`, `installed_version`/`update_available` reporting).
3. Reactive model-catalog cache freshness (`onboarding.offered(..., refresh=True)`,
   `onboarding.invalidate_offered()`, and automatic `adapter_fingerprint` change detection).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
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

from harness import onboarding, providers
from harness.host import connectors
from harness_external_agents import codex_config, host as ext_host, registry
from harness_external_agents.conversation import AcpConversationRun
from test_acp_conversation_run import _DummyConfig


def _write_pkg(pkg_dir: Path, name: str, version: str) -> Path:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pkg = pkg_dir / "package.json"
    pkg.write_text(json.dumps({"name": name, "version": version}), encoding="utf-8")
    return pkg


class TestCodexBinaryResolution(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        codex_config._LOCAL_CODEX_VERSION_CACHE.clear()
        self.adapter_root = self.root / "acp-cache" / "codex-acp-123"
        self.adapter_entry = (
            self.adapter_root
            / "node_modules"
            / "@agentclientprotocol"
            / "codex-acp"
            / "dist"
            / "index.js"
        )
        self.adapter_entry.parent.mkdir(parents=True, exist_ok=True)
        self.adapter_entry.write_text("// stub", encoding="utf-8")
        _write_pkg(
            self.adapter_root / "node_modules" / "@openai" / "codex",
            "@openai/codex",
            "0.176.1",
        )
        self.argv = ["node", str(self.adapter_entry)]

    def tearDown(self):
        codex_config._LOCAL_CODEX_VERSION_CACHE.clear()
        self._tmp.cleanup()

    def _make_local_codex(self, version: str) -> str:
        npm_dir = self.root / f"global-npm-{version}"
        npm_dir.mkdir(parents=True, exist_ok=True)
        shim = npm_dir / ("codex.CMD" if os.name == "nt" else "codex")
        shim.write_text("# stub", encoding="utf-8")
        _write_pkg(
            npm_dir / "node_modules" / "@openai" / "codex",
            "@openai/codex",
            version,
        )
        return str(shim)

    def test_prefers_newer_local_codex_over_stale_bundled_copy(self):
        local_exe = self._make_local_codex("0.177.1")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CODEX_PATH", None)
            with mock.patch.object(providers, "which_agent", return_value=local_exe):
                resolved = codex_config.resolve_codex_binary_path("acp:codex-acp", self.argv, {})
                self.assertEqual(resolved, local_exe)
                env = codex_config.apply_codex_binary_path("acp:codex-acp", self.argv, {"PATH": "x"})
                self.assertEqual(env["CODEX_PATH"], local_exe)

    def test_does_not_downgrade_when_local_codex_is_older_or_equal(self):
        for ver in ("0.175.0", "0.176.1", "0.176.1-alpha.2"):
            local_exe = self._make_local_codex(ver)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CODEX_PATH", None)
                with mock.patch.object(providers, "which_agent", return_value=local_exe):
                    resolved = codex_config.resolve_codex_binary_path("acp:codex-acp", self.argv, {})
                    self.assertIsNone(resolved, f"expected None for local {ver} <= bundled 0.176.1")

    def test_standalone_without_local_codex_keeps_bundled_copy(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CODEX_PATH", None)
            with mock.patch.object(providers, "which_agent", return_value=None):
                self.assertIsNone(codex_config.resolve_codex_binary_path("acp:codex-acp", self.argv, {}))

    def test_explicit_codex_path_env_wins(self):
        custom = "/custom/codex"
        self.assertEqual(
            codex_config.resolve_codex_binary_path("acp:codex-acp", self.argv, {"CODEX_PATH": custom}),
            custom,
        )
        with mock.patch.dict(os.environ, {"CODEX_PATH": "/env/codex"}):
            self.assertEqual(
                codex_config.resolve_codex_binary_path("acp:codex-acp", self.argv, {}),
                "/env/codex",
            )

    def test_non_codex_and_direct_codex_cli_are_untouched(self):
        local_exe = self._make_local_codex("0.177.1")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CODEX_PATH", None)
            with mock.patch.object(providers, "which_agent", return_value=local_exe):
                self.assertIsNone(codex_config.resolve_codex_binary_path("acp:claude-acp", self.argv, {}))
                self.assertIsNone(
                    codex_config.resolve_codex_binary_path("acp:codex-acp", ["codex", "app-server"], {})
                )

    def test_conversation_run_propagates_codex_path_and_scope_key(self):
        local_exe = self._make_local_codex("0.177.1")
        run_dir = self.root / "conv"
        run_dir.mkdir()
        cfg = _DummyConfig(agent="acp:codex-acp", model="gpt-6.3-astra")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CODEX_PATH", None)
            with mock.patch.object(providers, "which_agent", return_value=local_exe):
                run = AcpConversationRun(cfg, run_dir, self.argv, cwd=self.root, environment={})
                _, launch_env = run._prepare_peer_launch()
                self.assertEqual((launch_env or {}).get("CODEX_PATH"), local_exe)
                self.assertIn(f"codex_path={local_exe}", run._compute_peer_scope_key() or "")


class TestRegistryAdapterUpgradeAndCatalogFreshness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.home_dir.mkdir(parents=True)
        self.data_dir.mkdir(parents=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {"HARNESS_HOME": str(self.home_dir), "HARNESS_DATA": str(self.data_dir)},
        )
        self._env_patch.start()
        onboarding.invalidate_offered(None)

    def tearDown(self):
        onboarding.invalidate_offered(None)
        self._env_patch.stop()
        self._tmp.cleanup()

    def _seed_registry(self, catalog_ver: str, installed_ver: str | None = None):
        reg = self.home_dir / "acp-registry"
        (reg / "installed").mkdir(parents=True, exist_ok=True)
        (reg / "catalog.json").write_text(
            json.dumps({
                "version": "1.0.0",
                "agents": [{
                    "id": "codex-acp",
                    "name": "Codex",
                    "version": catalog_ver,
                    "distribution": {"npx": {"package": f"@agentclientprotocol/codex-acp@{catalog_ver}"}},
                }],
            }),
            encoding="utf-8",
        )
        if installed_ver is not None:
            (reg / "installed" / "codex-acp.json").write_text(
                json.dumps({"argv": ["node", "/fake/codex-acp.js"], "registry_env": {}, "version": installed_ver}),
                encoding="utf-8",
            )

    def test_agents_reports_update_available_and_upgrade_invalidates_cache(self):
        self._seed_registry(catalog_ver="2.14.0", installed_ver="2.12.1")
        rows = ext_host.agents()
        codex_row = next(r for r in rows if r["id"] == "acp:codex-acp")
        self.assertTrue(codex_row["installed"])
        self.assertEqual(codex_row["installed_version"], "2.12.1")
        self.assertEqual(codex_row["version"], "2.14.0")
        self.assertTrue(codex_row["update_available"])

        # Seed a stale cached catalog entry to prove agent_update invalidates it.
        onboarding._OFFERED[("acp:codex-acp", "")] = (
            1e12,
            {"models": [{"id": "gpt-6.2-astra", "name": "6.2 Astra"}], "current": "gpt-6.2-astra", "efforts": []},
        )

        def fake_install(identifier):
            self._seed_registry(catalog_ver="2.14.0", installed_ver="2.14.0")
            return "2.14.0"

        with mock.patch.object(registry, "refresh", return_value=1), \
             mock.patch.object(registry, "install", side_effect=fake_install) as mock_install:
            res = ext_host.agent_update("acp:codex-acp")
            self.assertTrue(res["updated"])
            self.assertEqual(res["previous_version"], "2.12.1")
            self.assertEqual(res["version"], "2.14.0")
            self.assertEqual(mock_install.call_count, 1)
            self.assertNotIn(("acp:codex-acp", ""), onboarding._OFFERED)

            # Second update without force is a no-op because versions now match.
            res2 = ext_host.agent_update("acp:codex-acp")
            self.assertFalse(res2["updated"])
            self.assertEqual(res2["version"], "2.14.0")
            self.assertEqual(mock_install.call_count, 1)

            # Force reinstalls even when versions match.
            res3 = ext_host.agent_update("acp:codex-acp", force=True)
            self.assertTrue(res3["updated"])
            self.assertEqual(mock_install.call_count, 2)

        rows_after = ext_host.agents()
        codex_after = next(r for r in rows_after if r["id"] == "acp:codex-acp")
        self.assertFalse(codex_after["update_available"])
        self.assertEqual(codex_after["installed_version"], "2.14.0")

    def test_connectors_agent_update_delegates_to_hook(self):
        self._seed_registry(catalog_ver="2.14.0", installed_ver="2.12.1")
        with mock.patch.object(
            connectors,
            "_hook",
            side_effect=lambda name, **kw: (
                (lambda ident, refresh=True, force=False: {"id": ident, "updated": True, "version": "2.14.0"})
                if name == "agent_update"
                else (lambda: [])
            ),
        ):
            res = connectors.agent_update("codex-acp")
            self.assertEqual(res, {"id": "acp:codex-acp", "updated": True, "version": "2.14.0"})

    def test_offered_auto_invalidates_on_fingerprint_change_and_explicit_refresh(self):
        calls = []
        fp = ["v1"]

        class _FakeAdapter:
            def __init__(self, models_list):
                self.ended = False
                self.closed = False
                self.capabilities = {
                    "config_options": [{
                        "id": "model",
                        "category": "model",
                        "currentValue": models_list[0]["value"],
                        "options": models_list,
                    }]
                }

            def open(self, *args, **kwargs):
                pass

            def close(self):
                self.closed = True
                self.ended = True

        created = []

        def fake_factory(provider, probe_dir, **kwargs):
            calls.append(fp[0])
            models_list = (
                [{"value": "gpt-6.2-astra", "name": "6.2 Astra"}]
                if fp[0] == "v1"
                else [
                    {"value": "gpt-6.3-astra", "name": "6.3 Astra"},
                    {"value": "gpt-6.2-astra", "name": "6.2 Astra"},
                ]
            )
            adapter = _FakeAdapter(models_list)
            created.append(adapter)
            return adapter

        with mock.patch.object(onboarding, "prepare_agent"), \
             mock.patch.object(onboarding, "_acp_adapter_factory", return_value=fake_factory), \
             mock.patch.object(onboarding, "_acp_adapter_fingerprint", side_effect=lambda p: (p, fp[0])):
            first = onboarding.offered(self.data_dir, "acp:codex-acp")
            self.assertEqual([m["id"] for m in first["models"]], ["gpt-6.2-astra"])
            self.assertEqual(len(calls), 1)

            # Same fingerprint -> served from cache without re-probing.
            second = onboarding.offered(self.data_dir, "acp:codex-acp")
            self.assertEqual([m["id"] for m in second["models"]], ["gpt-6.2-astra"])
            self.assertEqual(len(calls), 1)

            # Explicit refresh -> closes warm probe and re-probes immediately.
            third = onboarding.offered(self.data_dir, "acp:codex-acp", refresh=True)
            self.assertEqual(len(calls), 2)
            self.assertTrue(created[0].closed)
            self.assertEqual([m["id"] for m in third["models"]], ["gpt-6.2-astra"])

            # Fingerprint changes (e.g. user ran `npm i -g @openai/codex@latest`) -> auto-invalidates.
            fp[0] = "v2"
            fourth = onboarding.offered(self.data_dir, "acp:codex-acp")
            self.assertEqual(len(calls), 3)
            self.assertTrue(created[1].closed)
            self.assertEqual([m["id"] for m in fourth["models"]], ["gpt-6.3-astra", "gpt-6.2-astra"])


if __name__ == "__main__":
    unittest.main()
