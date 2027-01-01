"""A1.3 cross-surface SSOT contract tests for unified settings catalog and dual scopes.

Covers:
  T1. Single declaration completeness across src/harness/settings.py + packages/*/settings.toml
  T2. HTTP /api/settings/* permissions, persistence, inheritance, and atomic 400 invalid_request on cross-scope writes
  T3. Byte-level catalog & scope parity across HTTP API, TUI, CLI, and Desktop JS
  T4. Multi-partner isolation & global default inheritance without clobbering overrides
  T5. CLI `config` via live Host HTTP API + cross-scope rejection
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import helpers  # noqa: F401
from harness import cli, paths as harness_paths, settings as core_settings
from harness.host import address_file
from harness.host.http import Server
from harness.host.server import HostServer
from harness.host.tasks import TaskHost

try:
    from harness.tui import settings as tui_settings
except ModuleNotFoundError:  # pure-stdlib CI runners without optional prompt_toolkit
    tui_settings = None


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


class _RunningServer:
    def __init__(self, data_dir: Path, *, use_host_server: bool = False):
        self.data_dir = Path(data_dir)
        self.use_host_server = use_host_server
        self.server = None
        self.thread = None
        self.base_url = ""
        self.admin_token = ""

    def __enter__(self):
        if self.use_host_server:
            app_host = TaskHost(directory=self.data_dir)
            self.server = HostServer(("127.0.0.1", 0), app_host)
        else:
            self.server = Server(("127.0.0.1", 0), self.data_dir)
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"
        self.admin_token = self.server.token
        if self.use_host_server:
            addr = address_file(self.data_dir)
            addr.parent.mkdir(parents=True, exist_ok=True)
            addr.write_text(
                json.dumps({"url": self.base_url, "token": self.admin_token, "pid": os.getpid()}),
                encoding="utf-8",
            )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=5)


class A13SettingsSSOTContractTests(unittest.TestCase):
    def _with_repo_packages_env(self):
        pkg_dirs = [
            str(REPO_ROOT / "packages" / name)
            for name in ("agent", "app", "computer", "workspace")
            if (REPO_ROOT / "packages" / name / "settings.toml").is_file()
        ]
        return mock.patch.dict(os.environ, {harness_paths.PACKAGES_ENV: os.pathsep.join(pkg_dirs)})

    # ── T1. Single declaration completeness across settings.py + packages/*/settings.toml ──
    def test_t1_single_declaration_completeness(self):
        with self._with_repo_packages_env():
            doc = core_settings.schema_document()
            self.assertEqual(doc["version"], 1)
            pages = doc["pages"]
            schema = doc["schema"]

            # Verify every package settings.toml section is loaded into SCHEMA.
            for expected_section in ("agent", "app", "computer", "physical", "privacy", "workspace"):
                self.assertIn(expected_section, schema, f"missing package section {expected_section}")

            global_ids = [p["id"] for p in pages if p["scope"] == "global"]
            identity_ids = [p["id"] for p in pages if p["scope"] == "identity"]
            self.assertEqual(global_ids, ["account", "general", "model", "safety", "rules", "skills", "mcp", "packages", "about"])
            self.assertEqual(identity_ids, ["profile", "access", "learned", "channels", "budget", "usage"])
            self.assertEqual(set(global_ids) & set(identity_ids), set())
            all_page_ids = set(global_ids) | set(identity_ids)
            self.assertEqual(all_page_ids, {p["id"] for p in core_settings.CATALOG_PAGES})

            for section, keys in schema.items():
                for key, spec in keys.items():
                    name = f"{section}.{key}"
                    if not spec.get("shown", True):
                        continue
                    with self.subTest(setting=name):
                        self.assertIn(spec.get("scope"), ("global", "identity"))
                        self.assertIn(spec.get("page"), all_page_ids)
                        title = spec.get("title") or {}
                        self.assertTrue(str(title.get("en") or "").strip(), f"{name} missing en title")
                        self.assertTrue(str(title.get("zh") or "").strip(), f"{name} missing zh title")
                        self.assertTrue(str(spec.get("widget") or "").strip(), f"{name} missing widget")

    # ── T2. HTTP /api/settings/* permissions, persistence, and atomic cross-scope rejection ──
    def test_t2_http_settings_permissions_and_cross_scope_blocking(self):
        with self._with_repo_packages_env(), tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)

            with _RunningServer(data_dir) as srv:
                # (a) GET /api/settings/schema matches settings.schema_document() verbatim
                status, body = _http_json(srv.base_url, "GET", "/api/settings/schema", token=srv.admin_token)
                self.assertEqual(status, 200)
                self.assertEqual(body, core_settings.schema_document())

                for surface in ("app", "tui", "cli"):
                    st, surf_doc = _http_json(
                        srv.base_url, "GET", f"/api/settings/schema?surface={surface}", token=srv.admin_token
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(surf_doc, core_settings.schema_document(surface=surface))

                bad_st, bad_body = _http_json(
                    srv.base_url, "GET", "/api/settings/schema?surface=bogus", token=srv.admin_token
                )
                self.assertEqual(bad_st, 400)
                self.assertFalse(bad_body.get("ok", True))
                self.assertEqual((bad_body.get("error") or {}).get("code"), "invalid_request")

                # Create an unprivileged agent participant + token
                st_p, created_p = _http_json(
                    srv.base_url,
                    "POST",
                    "/api/participants",
                    token=srv.admin_token,
                    body={"participant_id": "agent-alpha", "display_name": "Alpha"},
                )
                self.assertEqual(st_p, 201)
                st_tok, issued = _http_json(
                    srv.base_url,
                    "POST",
                    "/api/participants/agent-alpha/tokens",
                    token=srv.admin_token,
                    body={"label": "test-agent"},
                )
                self.assertEqual(st_tok, 201)
                agent_token = issued["token"]

                # (b) Unprivileged agent cannot PATCH /api/settings/global -> 403
                st_deny, deny_body = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/global",
                    token=agent_token,
                    body={"general": {"theme": "dark"}},
                )
                self.assertEqual(st_deny, 403)
                self.assertEqual((deny_body.get("error") or {}).get("code"), "permission_denied")
                self.assertEqual((deny_body.get("error") or {}).get("permission"), "settings.global.write")

                # Grant settings.global.write to agent-alpha -> PATCH succeeds
                st_grant, _ = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/participants/agent-alpha/permissions",
                    token=srv.admin_token,
                    body={"grant": ["settings.global.write"]},
                )
                self.assertEqual(st_grant, 200)
                st_tok2, issued2 = _http_json(
                    srv.base_url,
                    "POST",
                    "/api/participants/agent-alpha/tokens",
                    token=srv.admin_token,
                    body={"label": "test-agent-unlocked"},
                )
                self.assertEqual(st_tok2, 201)
                unlocked_token = issued2["token"]

                st_ok, ok_body = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/global",
                    token=unlocked_token,
                    body={"general": {"theme": "dark"}},
                )
                self.assertEqual(st_ok, 200)
                self.assertTrue(ok_body["ok"])
                self.assertEqual(ok_body["values"]["general"]["theme"], "dark")

                # Verify settings.updated event emitted
                st_ev, ev_body = _http_json(
                    srv.base_url, "GET", "/api/events?after=0&topics=system", token=srv.admin_token
                )
                self.assertEqual(st_ev, 200)
                self.assertTrue(
                    any(e.get("type") == "settings.updated" and (e.get("payload") or {}).get("scope") == "global"
                        for e in ev_body.get("events") or []),
                    f"expected settings.updated global event in {ev_body}",
                )

                # (c) PATCH /api/settings/identity/{id} writes identity-scoped setting and null resets to global
                st_id, id_body = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/identity/agent-alpha",
                    token=srv.admin_token,
                    body={"agent.daily_budget": 7.5},
                )
                self.assertEqual(st_id, 200)
                self.assertEqual(id_body["partner_id"], "agent-alpha")
                self.assertEqual(id_body["values"]["agent.daily_budget"], 7.5)
                self.assertEqual(id_body["own"]["agent.daily_budget"], 7.5)
                id_file = data_dir / "agents" / "agent-alpha" / "settings.toml"
                self.assertTrue(id_file.is_file())
                before_bytes = id_file.read_bytes()

                # (d) Cross-scope write of global keys into identity endpoint -> 400 invalid_request, zero dirty writes
                for bad_payload in (
                    {"general.language": "zh"},
                    {"approvals.mode": "full"},
                    {"instructions.files": "CUSTOM.md"},
                    {"agent.daily_budget": 99.0, "general.language": "zh"},  # mixed batch must fail atomically
                ):
                    with self.subTest(payload=bad_payload):
                        st_x, body_x = _http_json(
                            srv.base_url,
                            "PATCH",
                            "/api/settings/identity/agent-alpha",
                            token=srv.admin_token,
                            body=bad_payload,
                        )
                        self.assertEqual(st_x, 400)
                        self.assertFalse(body_x.get("ok", True))
                        self.assertEqual((body_x.get("error") or {}).get("code"), "invalid_request")
                        self.assertEqual(id_file.read_bytes(), before_bytes, "disk must not be modified on rejection")

                # Reset agent.daily_budget to null -> inherits global default (0.0)
                st_rst, rst_body = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/identity/agent-alpha",
                    token=srv.admin_token,
                    body={"agent.daily_budget": None},
                )
                self.assertEqual(st_rst, 200)
                self.assertNotIn("agent.daily_budget", rst_body["own"])
                self.assertEqual(rst_body["values"]["agent.daily_budget"], 0.0)

            # Restart a fresh server on the same data_dir -> global setting persisted
            with _RunningServer(data_dir) as srv2:
                st_read, read_body = _http_json(srv2.base_url, "GET", "/api/settings/global", token=srv2.admin_token)
                self.assertEqual(st_read, 200)
                self.assertEqual(read_body["values"]["general"]["theme"], "dark")

    # ── T3. GUI / TUI / CLI / HTTP four-way byte-level catalog & scope parity ──
    def test_t3_gui_tui_cli_http_catalog_parity(self):
        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node is required to verify Desktop JS SSOT parity")

        with self._with_repo_packages_env(), tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            # 1. HTTP /api/settings/schema
            with _RunningServer(data_dir) as srv:
                st, http_doc = _http_json(srv.base_url, "GET", "/api/settings/schema", token=srv.admin_token)
                self.assertEqual(st, 200)

            http_pages = http_doc["pages"]
            http_global = [p["id"] for p in http_pages if p["scope"] == "global"]
            http_identity = [p["id"] for p in http_pages if p["scope"] == "identity"]
            http_all = [p["id"] for p in http_pages]

            # 2. TUI settings catalog & rows (live check when optional prompt_toolkit is installed)
            if tui_settings is not None:
                tui_all = list(tui_settings.ORDER)
                tui_global = [p["id"] for p in tui_settings.PAGE_BY_ID.values() if p["scope"] == "global"]
                tui_identity = [p["id"] for p in tui_settings.PAGE_BY_ID.values() if p["scope"] == "identity"]
                self.assertEqual(tui_all, http_all)
                self.assertEqual(tui_global, http_global)
                self.assertEqual(tui_identity, http_identity)
                for page in http_pages:
                    self.assertEqual(tui_settings.page_title(page["id"], "en"), page["title"]["en"])
                    self.assertEqual(tui_settings.page_title(page["id"], "zh"), page["title"]["zh"])

                tui_rows = tui_settings.settings_rows(core_settings.described(surface="tui"), {})
                for row in tui_rows:
                    sec, _, k = row["name"].partition(".")
                    self.assertEqual(
                        row["scope"], core_settings.SCHEMA[sec][k].scope, f"TUI scope drift on {row['name']}"
                    )

            # 3. CLI _config show --json & --identity filtering
            with mock.patch.dict(os.environ, {"HARNESS_DATA": str(data_dir)}):
                out_all = io.StringIO()
                with redirect_stdout(out_all):
                    rc_all = cli.main(["config", "show", "--json"])
                self.assertEqual(rc_all, 0)
                cli_all_rows = json.loads(out_all.getvalue())

                out_id = io.StringIO()
                with redirect_stdout(out_id):
                    rc_id = cli.main(["config", "show", "--identity", "p1", "--json"])
                self.assertEqual(rc_id, 0)
                cli_id_rows = json.loads(out_id.getvalue())

            self.assertTrue(cli_id_rows)
            self.assertTrue(all(r["scope"] == "identity" for r in cli_id_rows))
            expected_id_keys = {
                f"{sec}.{k}"
                for sec, keys in core_settings.SCHEMA.items()
                for k, spec in keys.items()
                if spec.shown and spec.scope == "identity"
            }
            self.assertEqual({r["setting"] for r in cli_id_rows}, expected_id_keys)
            for r in cli_all_rows:
                sec, _, k = r["setting"].partition(".")
                self.assertEqual(r["scope"], core_settings.SCHEMA[sec][k].scope)

            # 4. Desktop JS (settings_logic.js + shell_logic.js + settings.js renderNav)
            js_dir = (REPO_ROOT / "packages" / "app" / "ui" / "static" / "js").as_posix()
            probe = f"""
globalThis.location = {{ search: '', origin: 'http://localhost' }};
globalThis.document = {{ documentElement: {{ lang: 'en' }} }};
Object.defineProperty(globalThis, 'navigator', {{ value: {{ language: 'en' }}, configurable: true }});
globalThis.localStorage = {{ getItem: () => null, setItem() {{}}, removeItem() {{}} }};
const sl = await import('file:///{js_dir}/settings_logic.js');
const sh = await import('file:///{js_dir}/shell_logic.js');
const st = await import('file:///{js_dir}/settings.js');
const navHtml = st.renderNav({{ identity: {{ id: 'p1', name: 'P1' }}, identities: [] }}, 'general');
const navIds = [...navHtml.matchAll(/data-arg="([^"]+)"/g)].map(m => m[1]);
const customizeIds = sh.CUSTOMIZE_TABS.filter(Boolean).map(t => t[0]);
const partnerFlags = Object.fromEntries(sl.ALL_PAGE_IDS.map(id => [id, sh.isPartnerPage(id)]));
const catalogPages = sl.getCatalogPages();
console.log(JSON.stringify({{
    globalPages: sl.GLOBAL_PAGES,
    identityPages: sl.IDENTITY_PAGES,
    allPageIds: sl.ALL_PAGE_IDS,
    catalogPages,
    navIds,
    customizeIds,
    partnerFlags,
}}));
"""
            proc = subprocess.run(
                [node_bin, "--input-type=module", "-e", probe],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            js_data = json.loads(proc.stdout)

            self.assertEqual(js_data["globalPages"], http_global)
            self.assertEqual(js_data["identityPages"], http_identity)
            self.assertEqual(js_data["allPageIds"], http_all)
            self.assertEqual(js_data["navIds"], http_global)
            for gid in ("rules", "skills", "mcp"):
                self.assertIn(gid, js_data["navIds"])
                self.assertNotIn(gid, js_data["customizeIds"])
                self.assertFalse(js_data["partnerFlags"][gid])
            for iid in http_identity:
                self.assertIn(iid, js_data["customizeIds"])
                self.assertTrue(js_data["partnerFlags"][iid])
            for js_page, http_page in zip(js_data["catalogPages"], http_pages, strict=True):
                self.assertEqual(js_page["id"], http_page["id"])
                self.assertEqual(js_page["scope"], http_page["scope"])
                self.assertEqual(js_page["title"], http_page["title"])

    # ── T4. Multi-partner isolation & global default inheritance ──
    def test_t4_multi_partner_isolation_and_global_inheritance(self):
        with self._with_repo_packages_env(), tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with _RunningServer(data_dir) as srv:
                # Set partner A budget to 12.5
                st_a, res_a = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/identity/partner-a",
                    token=srv.admin_token,
                    body={"agent.daily_budget": 12.5},
                )
                self.assertEqual(st_a, 200)
                self.assertEqual(res_a["values"]["agent.daily_budget"], 12.5)
                self.assertEqual(res_a["own"]["agent.daily_budget"], 12.5)

                # Partner B still inherits global default (0.0); global config.toml untouched
                st_b, res_b = _http_json(
                    srv.base_url, "GET", "/api/settings/identity/partner-b", token=srv.admin_token
                )
                self.assertEqual(st_b, 200)
                self.assertEqual(res_b["values"]["agent.daily_budget"], 0.0)
                self.assertEqual(res_b["own"], {})
                self.assertEqual(core_settings.read(data_dir), {})

                # Update global default for agent.daily_budget to 4.0 -> B inherits 4.0, A keeps 12.5
                st_g, _ = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/global",
                    token=srv.admin_token,
                    body={"agent": {"daily_budget": 4.0}},
                )
                self.assertEqual(st_g, 200)

                _, res_b2 = _http_json(
                    srv.base_url, "GET", "/api/settings/identity/partner-b", token=srv.admin_token
                )
                _, res_a2 = _http_json(
                    srv.base_url, "GET", "/api/settings/identity/partner-a", token=srv.admin_token
                )
                self.assertEqual(res_b2["values"]["agent.daily_budget"], 4.0)
                self.assertEqual(res_a2["values"]["agent.daily_budget"], 12.5)

                # Reset partner A override to null -> A inherits global 4.0
                st_rst, res_a3 = _http_json(
                    srv.base_url,
                    "PATCH",
                    "/api/settings/identity/partner-a",
                    token=srv.admin_token,
                    body={"agent.daily_budget": None},
                )
                self.assertEqual(st_rst, 200)
                self.assertNotIn("agent.daily_budget", res_a3["own"])
                self.assertEqual(res_a3["values"]["agent.daily_budget"], 4.0)

    # ── T5. CLI config via live Host + cross-scope rejection ──
    def test_t5_cli_config_via_live_host_and_cross_scope_rejection(self):
        with self._with_repo_packages_env(), tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            with _RunningServer(data_dir, use_host_server=True) as srv:
                with mock.patch.dict(os.environ, {"HARNESS_DATA": str(data_dir)}):
                    # Set global setting through live Host
                    out_g = io.StringIO()
                    with redirect_stdout(out_g):
                        rc_g = cli.main(["config", "set", "general.theme", "dark"])
                    self.assertEqual(rc_g, 0)
                    _, g_snap = _http_json(srv.base_url, "GET", "/api/settings/global", token=srv.admin_token)
                    self.assertEqual(g_snap["values"]["general"]["theme"], "dark")

                    # Set identity setting through live Host
                    out_i = io.StringIO()
                    with redirect_stdout(out_i):
                        rc_i = cli.main(["config", "set", "--identity", "p1", "agent.daily_budget", "5"])
                    self.assertEqual(rc_i, 0)
                    _, i_snap = _http_json(srv.base_url, "GET", "/api/settings/identity/p1", token=srv.admin_token)
                    self.assertEqual(i_snap["values"]["agent.daily_budget"], 5.0)
                    self.assertEqual(i_snap["own"]["agent.daily_budget"], 5.0)

                    # Reject writing global key with --identity
                    err_buf = io.StringIO()
                    with redirect_stderr(err_buf):
                        rc_bad = cli.main(["config", "set", "--identity", "p1", "general.theme", "light"])
                    self.assertNotEqual(rc_bad, 0)
                    self.assertIn("global", err_buf.getvalue().lower())
                    _, g_after = _http_json(srv.base_url, "GET", "/api/settings/global", token=srv.admin_token)
                    self.assertEqual(g_after["values"]["general"]["theme"], "dark")

                    # Unset identity override through live Host -> reverts to global default
                    out_u = io.StringIO()
                    with redirect_stdout(out_u):
                        rc_u = cli.main(["config", "unset", "--identity", "p1", "agent.daily_budget"])
                    self.assertEqual(rc_u, 0)
                    _, i_after = _http_json(srv.base_url, "GET", "/api/settings/identity/p1", token=srv.admin_token)
                    self.assertNotIn("agent.daily_budget", i_after["own"])
                    self.assertEqual(i_after["values"]["agent.daily_budget"], 0.0)


if __name__ == "__main__":
    unittest.main()
