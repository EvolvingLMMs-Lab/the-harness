"""A2.3 Modules Workbench backend API, persistence, dependency planning, and permission tests.

Covers:
  1. Permission unlock symmetry (`modules.manage`): non-admin participant can read packages/tags/profiles,
     gets 403 on all write endpoints, and unlocks all mutations once granted `modules.manage`.
  2. Server-side persistence & restart readback: scope_mode, workspace_id, runtime params + param_specs,
     free tags, switch presets (profiles), has_update detection, single-module reset, and global reset.
  3. Dependency enable-with-deps: transitive enable preserving dependency params, 409 Conflict with
     missing_dependencies for uninstalled deps, and cycle-safe topological resolution.
  4. Compatibility across both bare `HostServer` (`http.Server`) and full `TaskServer` (`tasks.TaskServer`),
     `manager.installed()` returning `depends` as `dict`, `modules.updated` events, and zero reverse
     `harness_agent` coupling AST guard.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import helpers  # noqa: F401
from harness.app_services.modules import ModulesWorkbenchService
from harness.host.http import Server
from harness.host.tasks import TaskHost, TaskServer
from harness.packages.manager import Packages
from harness.packages.registry import publish


REPO_ROOT = Path(__file__).resolve().parent.parent


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str,
    body: dict | None = None,
) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(f"{base_url}{path}", data=data, method=method, headers=headers)
    try:
        with urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {"raw": raw}
        return err.code, payload


def _make_package(
    parent: Path,
    name: str,
    *,
    version: str = "0.1.0",
    summary: str = "",
    depends: dict[str, str] | None = None,
    settings_toml: str = "",
    config_keys_toml: str = "",
) -> Path:
    folder = parent / f"{name}-{version}"
    folder.mkdir(parents=True, exist_ok=True)
    dep_items = ", ".join(f'{k} = "{v}"' for k, v in (depends or {}).items())
    toml_lines = [
        "[package]",
        f'name = "{name}"',
        f'version = "{version}"',
        f'summary = "{summary or name}"',
        'harness = ">=0.1,<99"',
    ]
    if dep_items:
        toml_lines.append(f"depends = {{ {dep_items} }}")
    (folder / "package.toml").write_text("\n".join(toml_lines) + "\n", encoding="utf-8")
    if settings_toml:
        (folder / "settings.toml").write_text(settings_toml, encoding="utf-8")
    if config_keys_toml:
        (folder / "config_keys.toml").write_text(config_keys_toml, encoding="utf-8")
    return folder


class _RunningServer:
    def __init__(self, data_dir: Path, *, use_task_server: bool = False):
        self.data_dir = Path(data_dir)
        self.use_task_server = use_task_server
        self.server = None
        self.thread = None
        self.base_url = ""
        self.admin_token = ""

    def __enter__(self):
        if self.use_task_server:
            app_host = TaskHost(directory=self.data_dir)
            self.server = TaskServer(("127.0.0.1", 0), app_host)
        else:
            self.server = Server(("127.0.0.1", 0), self.data_dir)
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"
        self.admin_token = self.server.token
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=5)


class A23ModulesWorkbenchApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="harness-a23-")
        self.root = Path(self._tmp.name)
        self.home_dir = self.root / "home"
        self.data_dir = self.root / "data"
        self.registry_dir = self.root / "registry"
        self.src_dir = self.root / "pkg-src"
        for folder in (self.home_dir, self.data_dir, self.registry_dir, self.src_dir):
            folder.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.home_dir),
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_REGISTRY": str(self.registry_dir),
            },
        )
        self._env_patch.start()

    def tearDown(self):
        self._env_patch.stop()
        self._tmp.cleanup()

    def _publish(self, name: str, **kwargs) -> Path:
        folder = _make_package(self.src_dir, name, **kwargs)
        publish(self.registry_dir, folder, log=lambda *_: None)
        return folder

    def _install(self, *names: str) -> Packages:
        mgr = Packages(self.data_dir)
        mgr.install(list(names), log=lambda *_: None)
        return mgr

    def _register_agent(self, base_url: str, admin_token: str, agent_id: str = "agent-ops") -> str:
        code, created = _http_json(
            base_url,
            "POST",
            "/api/participants",
            token=admin_token,
            body={"participant_id": agent_id, "display_name": "Ops Agent"},
        )
        self.assertIn(code, (200, 201), created)
        code, tok = _http_json(
            base_url,
            "POST",
            f"/api/participants/{agent_id}/tokens",
            token=admin_token,
            body={"label": "ops-test"},
        )
        self.assertIn(code, (200, 201), tok)
        return tok["token"]

    # ── 1. Permission unlock symmetry (modules.manage) ──

    def test_1_permission_unlock_symmetry(self):
        self._publish(
            "mod-a",
            settings_toml='[mod_a]\n[mod_a.workers]\ndefault = 2\nkind = "int"\nbounds = [1, 16]\n',
        )
        self._publish("mod-b", depends={"mod-a": "^0.1"})
        self._install("mod-b")

        with _RunningServer(self.data_dir, use_task_server=False) as srv:
            agent_token = self._register_agent(srv.base_url, srv.admin_token, "agent-mod")

            # Read endpoints work for ordinary authenticated participant
            code, state = _http_json(srv.base_url, "GET", "/api/app/packages", token=agent_token)
            self.assertEqual(code, 200, state)
            self.assertEqual(sorted(p["name"] for p in state["packages"]), ["mod-a", "mod-b"])

            code, tags_res = _http_json(srv.base_url, "GET", "/api/app/packages/tags", token=agent_token)
            self.assertEqual(code, 200, tags_res)
            code, prof_res = _http_json(srv.base_url, "GET", "/api/app/packages/profiles", token=agent_token)
            self.assertEqual(code, 200, prof_res)

            # All write endpoints return 403 permission_denied with permission == "modules.manage"
            write_calls = [
                ("PATCH", "/api/app/packages/mod-a/config", {"scope_mode": "workspace", "workspace_id": "ws-1"}),
                ("PUT", "/api/app/packages/tags", {"package_name": "mod-a", "tags": ["ops"]}),
                ("POST", "/api/app/packages/profiles", {"name": "focus", "states": {"mod-a": True}}),
                ("POST", "/api/app/packages/mod-b/enable-with-deps", {}),
                ("POST", "/api/app/packages/reset", {}),
                ("DELETE", "/api/app/packages/profiles/focus", None),
            ]
            for method, path, body in write_calls:
                code, err = _http_json(srv.base_url, method, path, token=agent_token, body=body)
                self.assertEqual(code, 403, f"{method} {path} expected 403, got {code}: {err}")
                self.assertEqual(err.get("error", {}).get("code"), "permission_denied")
                self.assertEqual(err.get("error", {}).get("permission"), "modules.manage")

            # Grant `modules.manage` to the agent
            code, granted = _http_json(
                srv.base_url,
                "PATCH",
                "/api/participants/agent-mod/permissions",
                token=srv.admin_token,
                body={"grant": ["modules.manage"]},
            )
            self.assertEqual(code, 200, granted)

            # Same HTTP endpoints now succeed for the authorized agent
            code, res = _http_json(
                srv.base_url,
                "PATCH",
                "/api/app/packages/mod-a/config",
                token=agent_token,
                body={"scope_mode": "workspace", "workspace_id": "ws-agent", "params": {"mod_a.workers": 6}},
            )
            self.assertEqual(code, 200, res)
            self.assertEqual(res["config"]["scope_mode"], "workspace")
            self.assertEqual(res["config"]["params"]["mod_a.workers"], 6)

            code, res = _http_json(
                srv.base_url,
                "PUT",
                "/api/app/packages/tags",
                token=agent_token,
                body={"package_name": "mod-a", "tags": ["automation", "core-ops"]},
            )
            self.assertEqual(code, 200, res)
            self.assertEqual(res["tags"], ["automation", "core-ops"])

            code, res = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/profiles",
                token=agent_token,
                body={"name": "agent-preset", "states": {"mod-a": True, "mod-b": False}},
            )
            self.assertEqual(code, 200, res)

            code, res = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/mod-b/enable-with-deps",
                token=agent_token,
                body={},
            )
            self.assertEqual(code, 200, res)

            code, res = _http_json(
                srv.base_url,
                "DELETE",
                "/api/app/packages/profiles/agent-preset",
                token=agent_token,
            )
            self.assertEqual(code, 200, res)

            code, res = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/reset",
                token=agent_token,
                body={},
            )
            self.assertEqual(code, 200, res)

    # ── 2. Persistence across restart, param_specs, has_update, single/global reset ──

    def test_2_persistence_restart_readback_and_reset(self):
        self._publish(
            "mod-alpha",
            version="0.1.0",
            settings_toml=(
                "[alpha]\n"
                "[alpha.mode]\n"
                'default = "auto"\n'
                'kind = "choice"\n'
                'choices = ["auto", "fast"]\n'
                'title = { en = "Mode", zh = "模式" }\n'
                "[alpha.retries]\n"
                "default = 3\n"
                'kind = "int"\n'
                "bounds = [0, 10]\n"
                "[alpha.strict]\n"
                "default = false\n"
                'kind = "bool"\n'
            ),
            config_keys_toml='"alpha.endpoint" = "Custom endpoint override"\n',
        )
        self._publish("mod-beta", version="0.1.0", depends={"mod-alpha": "^0.1"})
        mgr = self._install("mod-beta")
        # Verify manager.installed() returns depends as dict (critical compatibility with describe())
        installed_raw = {row["name"]: row for row in mgr.installed()}
        self.assertIsInstance(installed_raw["mod-beta"]["depends"], dict)
        self.assertEqual(installed_raw["mod-beta"]["depends"], {"mod-alpha": "^0.1"})

        # Publish newer version 0.2.0 of mod-alpha in local registry to verify has_update
        self._publish("mod-alpha", version="0.2.0")

        # First server session: write config, tags, profile
        with _RunningServer(self.data_dir, use_task_server=True) as srv:
            code, initial = _http_json(srv.base_url, "GET", "/api/app/packages", token=srv.admin_token)
            self.assertEqual(code, 200, initial)
            by_name = {p["name"]: p for p in initial["packages"]}
            self.assertTrue(by_name["mod-alpha"]["has_update"])
            self.assertEqual(by_name["mod-alpha"]["latest_version"], "0.2.0")
            self.assertIsInstance(by_name["mod-beta"]["depends"], dict)
            self.assertEqual(by_name["mod-beta"]["requires"], ["mod-alpha"])
            spec_keys = [s["key"] for s in by_name["mod-alpha"]["param_specs"]]
            self.assertIn("alpha.mode", spec_keys)
            self.assertIn("alpha.retries", spec_keys)
            self.assertIn("alpha.strict", spec_keys)
            self.assertIn("alpha.endpoint", spec_keys)

            code, patched = _http_json(
                srv.base_url,
                "PATCH",
                "/api/app/packages/mod-alpha/config",
                token=srv.admin_token,
                body={
                    "scope_mode": "workspace",
                    "workspace_id": "ws-dev",
                    "params": {"alpha.mode": "fast", "alpha.retries": 7, "alpha.strict": True},
                },
            )
            self.assertEqual(code, 200, patched)
            code, _ = _http_json(
                srv.base_url,
                "PUT",
                "/api/app/packages/tags",
                token=srv.admin_token,
                body={"package_name": "mod-alpha", "tags": ["nightly", "perf"]},
            )
            self.assertEqual(code, 200)
            code, _ = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/profiles",
                token=srv.admin_token,
                body={"name": "minimal", "states": {"mod-alpha": True, "mod-beta": False}},
            )
            self.assertEqual(code, 200)
            code, _ = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/enable",
                token=srv.admin_token,
                body={"name": "mod-beta", "on": False},
            )
            self.assertEqual(code, 200)

        # Second server session (restart): verify full readback from platform.sqlite3
        with _RunningServer(self.data_dir, use_task_server=True) as srv:
            code, state = _http_json(srv.base_url, "GET", "/api/app/packages", token=srv.admin_token)
            self.assertEqual(code, 200, state)
            by_name = {p["name"]: p for p in state["packages"]}
            alpha = by_name["mod-alpha"]
            beta = by_name["mod-beta"]

            self.assertEqual(alpha["scope_mode"], "workspace")
            self.assertEqual(alpha["workspace_id"], "ws-dev")
            self.assertEqual(alpha["params"], {"alpha.mode": "fast", "alpha.retries": 7, "alpha.strict": True})
            self.assertEqual(set(alpha["changed_params"]), {"alpha.mode", "alpha.retries", "alpha.strict"})
            self.assertTrue(alpha["changed"])
            self.assertEqual(alpha["user_tags"], ["nightly", "perf"])
            self.assertEqual(state["user_tags"].get("mod-alpha"), ["nightly", "perf"])
            self.assertEqual(len(state["profiles"]), 1)
            self.assertEqual(state["profiles"][0]["name"], "minimal")
            self.assertEqual(state["profiles"][0]["states"], {"mod-alpha": True, "mod-beta": False})
            self.assertFalse(beta["enabled"])
            self.assertTrue(beta["changed"])

            # Single-module reset clears mod-alpha overrides
            code, after_one = _http_json(
                srv.base_url,
                "PATCH",
                "/api/app/packages/mod-alpha/config",
                token=srv.admin_token,
                body={"reset": True},
            )
            self.assertEqual(code, 200, after_one)
            by_name = {p["name"]: p for p in after_one["packages"]}
            self.assertFalse(by_name["mod-alpha"]["changed"])
            self.assertEqual(by_name["mod-alpha"]["scope_mode"], "global")
            self.assertEqual(by_name["mod-alpha"]["params"], {})
            # mod-beta is still disabled/changed
            self.assertTrue(by_name["mod-beta"]["changed"])

            # Global reset restores mod-beta enabled=True and all defaults
            code, after_all = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/reset",
                token=srv.admin_token,
                body={},
            )
            self.assertEqual(code, 200, after_all)
            for pkg in after_all["packages"]:
                self.assertFalse(pkg["changed"], pkg)
                self.assertTrue(pkg["enabled"], pkg)
                self.assertEqual(pkg["scope_mode"], "global")

            # Verify modules.updated events were emitted on EventBus
            code, evs = _http_json(srv.base_url, "GET", "/api/events?topics=system", token=srv.admin_token)
            self.assertEqual(code, 200, evs)
            ev_types = [e["type"] for e in evs.get("events", [])]
            self.assertIn("modules.updated", ev_types)

    # ── 3. Dependency enable-with-deps (preserving params) + 409 missing_dependencies + cycles ──

    def test_3_enable_with_deps_preserves_params_and_detects_missing(self):
        self._publish(
            "mod-a",
            settings_toml='[mod_a]\n[mod_a.workers]\ndefault = 2\nkind = "int"\nbounds = [1, 32]\n',
        )
        self._publish("mod-b", depends={"mod-a": "^0.1"})
        mgr = self._install("mod-b")

        # Manually register an installed package with a missing dependency (`mod-missing`)
        orphan_folder = _make_package(self.src_dir, "mod-c", depends={"mod-missing": "^0.1"})
        user_list = mgr.user()
        from harness.packages.state import Record

        user_list.packages["mod-c"] = Record(
            "mod-c",
            "0.1.0",
            "",
            f"path:{orphan_folder}",
            path=str(orphan_folder),
            enabled=False,
        )
        user_list.write()

        with _RunningServer(self.data_dir, use_task_server=True) as srv:
            # Customize mod-a params, then disable both mod-a and mod-b
            code, _ = _http_json(
                srv.base_url,
                "PATCH",
                "/api/app/packages/mod-a/config",
                token=srv.admin_token,
                body={"scope_mode": "workspace", "workspace_id": "ws-keep", "params": {"mod_a.workers": 12}},
            )
            self.assertEqual(code, 200)
            for target in ("mod-b", "mod-a"):
                code, _ = _http_json(
                    srv.base_url,
                    "POST",
                    "/api/app/packages/enable",
                    token=srv.admin_token,
                    body={"name": target, "on": False},
                )
                self.assertEqual(code, 200)

            # Enable mod-b with deps: both mod-a and mod-b turn on, mod-a's params stay intact
            code, res = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/mod-b/enable-with-deps",
                token=srv.admin_token,
                body={},
            )
            self.assertEqual(code, 200, res)
            self.assertEqual(res["enabled"], ["mod-a", "mod-b"])
            by_name = {p["name"]: p for p in res["packages"]}
            self.assertTrue(by_name["mod-a"]["enabled"])
            self.assertTrue(by_name["mod-b"]["enabled"])
            self.assertEqual(by_name["mod-a"]["params"], {"mod_a.workers": 12})
            self.assertEqual(by_name["mod-a"]["scope_mode"], "workspace")
            self.assertEqual(by_name["mod-a"]["workspace_id"], "ws-keep")

            # Missing uninstalled dependency returns 409 Conflict with missing_dependencies
            code, err = _http_json(
                srv.base_url,
                "POST",
                "/api/app/packages/mod-c/enable-with-deps",
                token=srv.admin_token,
                body={},
            )
            self.assertEqual(code, 409, err)
            self.assertEqual(err.get("missing_dependencies"), ["mod-missing"])

        # Cycle safety check in resolve_enable_plan
        plan = ModulesWorkbenchService.resolve_enable_plan(
            "cyc-b",
            [
                {"name": "cyc-a", "enabled": False, "depends": {"cyc-b": "*"}},
                {"name": "cyc-b", "enabled": False, "depends": {"cyc-a": "*"}},
            ],
        )
        self.assertEqual(plan["missing_dependencies"], [])
        self.assertEqual(set(plan["to_enable"]), {"cyc-a", "cyc-b"})

    # ── 4. Zero reverse-coupling AST guard (no harness_agent imports in app/modules) ──

    def test_4_zero_reverse_coupling_ast_guard(self):
        targets = [REPO_ROOT / "src" / "harness" / "app_services" / "modules.py"]
        targets.extend(sorted((REPO_ROOT / "packages" / "app").rglob("*.py")))
        offenders: list[str] = []
        for path in targets:
            if any(part in ("__pycache__", ".deps") for part in path.parts):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "harness_agent" or alias.name.startswith("harness_agent."):
                            offenders.append(f"{path}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "harness_agent" or node.module.startswith("harness_agent."):
                        offenders.append(f"{path}:{node.lineno}: from {node.module}")
        self.assertEqual(offenders, [], f"Forbidden harness_agent imports: {offenders}")


if __name__ == "__main__":
    unittest.main()
