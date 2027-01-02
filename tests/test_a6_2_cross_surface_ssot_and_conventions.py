"""A6.2 cross-surface SSOT & AGENTS.md convention contract tests.

Locks the 7 Track A closing invariants across GUI, TUI, CLI, and App Host:
1. Zero reverse coupling from `src/harness/` and `packages/app/` to `packages/agent/`,
   plus pure stdlib boundary for core host/app_services/settings modules and `tools/check.py app`.
2. Zero `"owner"` privilege/identity hardcoding across unified protocol, App services, TUI, and v2 JS.
3. Cross-surface 6-domain route parity (Talk, Moments, Calendar, Partners, Settings, Approvals + `/api/me`)
   and zero `location`/地点 field across Moments on all surfaces.
4. Settings catalog SSOT parity across `harness.settings`, TUI, CLI, and desktop JS with zero
   global/identity scope overlap.
5. Interface copy hygiene across v2 desktop JS and TUI views (no explanatory empty states,
   filler reassurance, verbose placeholder explanations, or hardcoded art-style names).
6. Single-source UI components (`sash.js`, `agent_picker.js`, `models.js`) and clean page
   boundaries (Talk/Moments/Calendar do not mount model pickers or terminal/diff panels).
7. Unified CI verification registration in `tools/dev_check.py` (`"app"` in `CLEAN_PACKAGES`,
   all 6 Track A contract test modules in `CORE_TESTS` and `WINDOWS_CORE_TESTS`, and `tui` group).
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from harness import settings as harness_settings  # noqa: E402
from harness.host import auth as harness_auth  # noqa: E402
from harness.host import http as harness_http  # noqa: E402

try:
    from harness.tui import settings as tui_settings  # noqa: E402
except ModuleNotFoundError:  # pure-stdlib CI runners without optional prompt_toolkit
    tui_settings = None

import dev_check  # noqa: E402


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _strip_js_comments(source: str) -> str:
    out = re.sub(r"/\*[\s\S]*?\*/", "", source)
    return re.sub(r"(?m)(^|[^:\\])//[^\n]*$", r"\1", out)


def _strip_py_comments(source: str) -> str:
    return re.sub(r"(?m)#[^\n]*$", "", source)


class A62CrossSurfaceSsotAndConventionsTests(unittest.TestCase):
    # 1) Zero reverse coupling & clean SDK/stdlib boundaries
    def test_zero_reverse_coupling_from_app_and_core_to_agent(self):
        violations: list[str] = []
        for base in (ROOT / "src" / "harness", ROOT / "packages" / "app"):
            for path in sorted(base.rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            if alias.name == "harness_agent" or alias.name.startswith(
                                ("harness_agent.", "packages.agent")
                            ):
                                violations.append(
                                    f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}"
                                )
                    elif isinstance(node, ast.ImportFrom):
                        mod = node.module or ""
                        if mod == "harness_agent" or mod.startswith(("harness_agent.", "packages.agent")):
                            violations.append(
                                f"{path.relative_to(ROOT)}:{node.lineno}: from {mod} import ..."
                            )
        self.assertEqual(violations, [], f"Forbidden reverse imports to packages/agent: {violations}")

        # Core unified App Host, App services, and settings modules stay pure stdlib + harness.*
        stdlib = set(sys.stdlib_module_names)
        core_paths = [
            ROOT / "src" / "harness" / "settings.py",
            *sorted((ROOT / "src" / "harness" / "host").glob("*.py")),
            *sorted((ROOT / "src" / "harness" / "app_services").glob("*.py")),
        ]
        non_stdlib: list[str] = []
        for path in core_paths:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top not in stdlib and top != "harness":
                            non_stdlib.append(f"{path.relative_to(ROOT)}:{node.lineno}: {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    if top not in stdlib and top != "harness":
                        non_stdlib.append(f"{path.relative_to(ROOT)}:{node.lineno}: {node.module}")
        self.assertEqual(non_stdlib, [], f"Core harness modules must stay stdlib-only: {non_stdlib}")

        # Verify `tools/check.py app` passes cleanly.
        env = {**os.environ, "PYTHONPATH": dev_check.build_pythonpath(ROOT, os.environ.get("PYTHONPATH"))}
        proc = subprocess.run(
            [sys.executable, "tools/check.py", "app"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"tools/check.py app failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("app: ok", proc.stdout)

    # 2) Zero "owner" privilege hardcoding across unified protocol, App services, TUI, and v2 JS
    def test_zero_owner_privilege_hardcoding(self):
        # Spoof-field rejection set in auth.py must explicitly reject legacy owner-spoofing keys.
        self.assertIn("from_owner", harness_auth.SPOOF_FIELDS)
        self.assertIn("authority", harness_auth.SPOOF_FIELDS)
        self.assertIn("by", harness_auth.SPOOF_FIELDS)
        self.assertIn("actor_id", harness_auth.SPOOF_FIELDS)
        self.assertIn("sender_id", harness_auth.SPOOF_FIELDS)

        # Precise privilege/identity-comparison & spoof-branch patterns (does NOT flag
        # allowed `bootstrap_admin_id: str = "owner"` or explanatory comments).
        py_forbidden = re.compile(
            r"""(?:
                [!=]=\s*["']owner["']
                | ["']owner["']\s*[!=]=
                | \bfrom_owner\b
                | \bisOwner\b
                | \b(?:by|authority|actor_id|sender_id)\s*=\s*["']owner["']
            )""",
            re.VERBOSE,
        )

        py_targets = [
            *(ROOT / "src" / "harness" / "host" / name for name in ("auth.py", "acl.py", "http.py", "app_client.py")),
            *sorted((ROOT / "src" / "harness" / "app_services").glob("*.py")),
            *(ROOT / "src" / "harness" / "tui" / name for name in ("talk.py", "moments.py", "approvals.py", "calendar.py")),
        ]
        py_hits: list[str] = []
        for path in py_targets:
            self.assertTrue(path.is_file(), f"Missing target file: {path}")
            rel = path.relative_to(ROOT).as_posix()
            text = _strip_py_comments(path.read_text(encoding="utf-8"))
            for lineno, line in enumerate(text.splitlines(), 1):
                # Allow auth.py SPOOF_FIELDS literal blocklist entry `"from_owner",`.
                if rel == "src/harness/host/auth.py" and re.fullmatch(r'\s*"from_owner",?\s*', line):
                    continue
                if py_forbidden.search(line):
                    py_hits.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(py_hits, [], f"Hardcoded owner privilege/spoof branches found in Python: {py_hits}")

        # Pure v2 shell/workbench/studio JS modules must have zero owner privilege/identity checks.
        strict_js_targets = (
            "packages/app/ui/static/js/rail.js",
            "packages/app/ui/static/js/partner_studio.js",
            "packages/app/ui/static/js/modules_workbench.js",
        )
        strict_js_forbidden = re.compile(
            r"""(?:
                [!=]==?\s*["']owner["']
                | ["']owner["']\s*[!=]==?
                | \bfrom_owner\b
                | \bisOwner\b
                | \b(?:by|authority)\s*[:=]\s*["']owner["']
            )""",
            re.VERBOSE,
        )
        js_hits: list[str] = []
        for rel in strict_js_targets:
            cleaned = _strip_js_comments(_read(rel))
            for lineno, line in enumerate(cleaned.splitlines(), 1):
                if strict_js_forbidden.search(line):
                    js_hits.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(js_hits, [], f"Hardcoded owner privilege branches found in v2 JS: {js_hits}")

        # Social/picker JS modules must never gate privileges by comparing against "owner"
        # and must resolve self identity from `/api/me` (`app.me?.participant_id` / `myId`).
        priv_js_forbidden = re.compile(
            r"""(?:
                \b(?:authority|role|participant_id|actor_id)\s*[!=]==?\s*["']owner["']
                | \b(?:by|authority)\s*[:=]\s*["']owner["']
            )""",
            re.VERBOSE,
        )
        for rel in (
            "packages/app/ui/static/js/talk.js",
            "packages/app/ui/static/js/talk_logic.js",
            "packages/app/ui/static/js/moments.js",
            "packages/app/ui/static/js/moments_logic.js",
            "packages/app/ui/static/js/agent_picker.js",
        ):
            cleaned = _strip_js_comments(_read(rel))
            for lineno, line in enumerate(cleaned.splitlines(), 1):
                self.assertIsNone(
                    priv_js_forbidden.search(line),
                    f"Hardcoded owner privilege check in {rel}:{lineno}: {line.strip()}",
                )
        self.assertIn("app.me?.participant_id", _read("packages/app/ui/static/js/talk.js"))
        self.assertIn("app.me?.participant_id", _read("packages/app/ui/static/js/moments.js"))

    # 3) Cross-surface 6-domain route parity + zero Moments location field
    def test_cross_surface_six_domain_route_parity(self):
        api_js = _read("packages/app/ui/static/js/api.js")
        settings_js = _read("packages/app/ui/static/js/settings.js")
        app_js = _read("packages/app/ui/static/js/app.js")
        desktop_api_corpus = "\n".join((api_js, settings_js, app_js))
        app_client_py = _read("src/harness/host/app_client.py")
        http_py = _read("src/harness/host/http.py")

        # 3a. Routes that MUST be aligned across Desktop JS, AppClient (TUI/CLI), and Host HTTP
        shared_three_surface_routes = (
            "/api/me",
            "/api/events/stream",
            "/api/talk/threads",
            "/api/talk/dm",
            "/api/talk/create_group",
            "/api/talk/send",
            "/api/talk/msg_act",
            "/api/talk/thread_act",
            "/api/talk/read",
            "/api/talk/search",
            "/api/moments/feed",
            "/api/moments/publish",
            "/api/moments/delete",
            "/api/moments/like",
            "/api/moments/comment",
            "/api/moments/delete_comment",
            "/api/moments/read",
            "/api/partners",
            "/api/settings/schema",
            "/api/settings/global",
            "/api/settings/identity/",
            "/api/approvals",
        )
        for route in shared_three_surface_routes:
            self.assertIn(route, desktop_api_corpus, f"Desktop JS missing unified route {route}")
            self.assertIn(route, app_client_py, f"AppClient missing unified route {route}")

        # Parameterized routes in both desktop JS and AppClient
        self.assertRegex(api_js, r"/api/talk/threads/\$\{[^}]+\}/messages")
        self.assertIn("/api/talk/threads/{tid}/messages", app_client_py)
        self.assertRegex(api_js, r"/api/approvals/\$\{[^}]+\}/decide")
        self.assertIn("/api/approvals/{aid}/decide", app_client_py)

        # Unified Calendar REST contract aligned between AppClient (TUI/CLI) and Host HTTP
        self.assertIn("/api/calendar/events", app_client_py)
        self.assertIn("/api/calendar/events/{eid}/restore", app_client_py)

        # 3b. HTTP Handler MUST expose handlers for every 6-domain route (GET + write)
        handler_cls = harness_http.Handler
        required_handler_methods = (
            "get_me",
            "patch_me",
            "get_events_stream",
            "get_talk_threads",
            "get_talk_thread_messages",
            "post_talk_dm",
            "post_talk_create_group",
            "post_talk_send",
            "post_talk_msg_act",
            "post_talk_thread_act",
            "post_talk_read",
            "get_talk_search",
            "get_moments_feed",
            "post_moments_publish",
            "post_moments_delete",
            "post_moments_like",
            "post_moments_comment",
            "post_moments_delete_comment",
            "post_moments_read",
            "post_moments_media",
            "get_moments_media_item",
            "get_calendar_events",
            "post_calendar_events",
            "patch_calendar_event",
            "delete_calendar_event",
            "post_calendar_event_restore",
            "get_partners",
            "get_partner_item",
            "post_partners",
            "patch_partner_item",
            "delete_partner_item",
            "get_settings_schema",
            "get_settings_global",
            "patch_settings_global",
            "get_settings_identity",
            "patch_settings_identity",
            "get_approvals",
            "post_approval_decide",
        )
        for method_name in required_handler_methods:
            self.assertTrue(
                hasattr(handler_cls, method_name),
                f"HostHandler missing required 6-domain handler: {method_name}",
            )
        for pattern in (
            "/api/settings/schema",
            "/api/settings/global",
            "/api/settings/identity/",
            "/api/talk/threads/",
            "/api/calendar/events/",
            "/api/approvals/",
            "/api/partners",
            "/api/me",
        ):
            self.assertIn(pattern, http_py, f"http.py missing route registration for {pattern}")

        # 3c. Moments has ZERO `location` / 地点 field or input across all surfaces (per A4.2)
        moments_location_pat = re.compile(r"\blocation\b|地点", re.IGNORECASE)
        moments_files = (
            "src/harness/app_services/moments.py",
            "src/harness/tui/moments.py",
            "packages/app/ui/static/js/moments.js",
            "packages/app/ui/static/js/moments_logic.js",
        )
        loc_hits: list[str] = []
        for rel in moments_files:
            raw = _read(rel)
            if rel.endswith(".py"):
                # Strip docstrings & comments so only executable code is scanned
                tree = ast.parse(raw, filename=rel)
                doc_lines: set[int] = set()
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        if (
                            node.body
                            and isinstance(node.body[0], ast.Expr)
                            and isinstance(node.body[0].value, ast.Constant)
                            and isinstance(node.body[0].value.value, str)
                        ):
                            doc_node = node.body[0]
                            for ln in range(doc_node.lineno, (doc_node.end_lineno or doc_node.lineno) + 1):
                                doc_lines.add(ln)
                cleaned = _strip_py_comments(raw)
                for lineno, line in enumerate(cleaned.splitlines(), 1):
                    if lineno in doc_lines:
                        continue
                    if moments_location_pat.search(line):
                        loc_hits.append(f"{rel}:{lineno}: {line.strip()}")
            else:
                cleaned = _strip_js_comments(raw)
                for lineno, line in enumerate(cleaned.splitlines(), 1):
                    # Allow browser `location.origin` URL base resolution
                    line_no_origin = re.sub(r"\blocation\.origin\b", "", line)
                    if moments_location_pat.search(line_no_origin):
                        loc_hits.append(f"{rel}:{lineno}: {line.strip()}")
        self.assertEqual(loc_hits, [], f"Moments must not expose location/地点 field or input: {loc_hits}")

    # 4) Settings catalog SSOT parity across all surfaces & zero scope overlap
    def test_settings_catalog_parity_across_all_surfaces(self):
        base_cat = harness_settings.catalog()
        app_cat = harness_settings.catalog(surface="app")
        tui_cat = harness_settings.catalog(surface="tui")
        cli_cat = harness_settings.catalog(surface="cli")

        base_pages = [(p["id"], p["scope"]) for p in base_cat["pages"]]
        self.assertEqual([(p["id"], p["scope"]) for p in app_cat["pages"]], base_pages)
        self.assertEqual([(p["id"], p["scope"]) for p in tui_cat["pages"]], base_pages)
        self.assertEqual([(p["id"], p["scope"]) for p in cli_cat["pages"]], base_pages)

        # Global vs Identity page IDs must be strictly disjoint
        global_ids = {p["id"] for p in base_cat["pages"] if p["scope"] == "global"}
        identity_ids = {p["id"] for p in base_cat["pages"] if p["scope"] == "identity"}
        self.assertTrue(global_ids)
        self.assertTrue(identity_ids)
        self.assertEqual(global_ids & identity_ids, set(), "Global and identity settings pages must not overlap")

        # Global vs Identity setting keys must be strictly disjoint
        global_keys: set[str] = set()
        identity_keys: set[str] = set()
        for p in base_cat["pages"]:
            target = global_keys if p["scope"] == "global" else identity_keys
            target.update(p.get("keys") or ())
        self.assertEqual(
            global_keys & identity_keys,
            set(),
            f"Setting keys appear in both global and identity scopes: {global_keys & identity_keys}",
        )

        # TUI ORDER matches backend SSOT catalog page order verbatim
        if tui_settings is not None:
            self.assertEqual(tui_settings.ORDER, tuple(p["id"] for p in tui_cat["pages"]))
        else:
            tui_src = _read("src/harness/tui/settings.py")
            self.assertIn('catalog(surface="tui")', tui_src)
            self.assertIn("ORDER = tuple(", tui_src)

        # Desktop settings_logic.js default catalog matches backend SSOT page IDs & scopes verbatim
        js_src = _read("packages/app/ui/static/js/settings_logic.js")
        js_pages = re.findall(r"\{\s*id:\s*'([^']+)'\s*,\s*scope:\s*'(global|identity)'", js_src)
        self.assertEqual(
            js_pages,
            base_pages,
            "Desktop settings_logic.js DEFAULT_CATALOG_PAGES drifted from harness.settings.CATALOG_PAGES",
        )

        # CLI settings command consumes unified Host settings endpoints & SSOT validation
        cli_src = _read("src/harness/cli.py")
        self.assertIn("/api/settings/global", cli_src)
        self.assertIn("/api/settings/identity/", cli_src)
        self.assertIn("validate_scope_entries", cli_src)

    # 5) Interface copy hygiene across v2 desktop JS and TUI views (AGENTS.md / #pr-copy)
    def test_v2_interface_copy_hygiene(self):
        copy_targets = [
            *(
                ROOT / "packages" / "app" / "ui" / "static" / "js" / name
                for name in (
                    "talk.js",
                    "moments.js",
                    "bot_wizard.js",
                    "partner_studio.js",
                    "modules_workbench.js",
                    "rail.js",
                    "update.js",
                    "palette.js",
                )
            ),
            *sorted((ROOT / "packages" / "app" / "ui" / "static" / "js" / "pages").glob("*.js")),
            *(ROOT / "src" / "harness" / "tui" / name for name in ("talk.py", "moments.py", "approvals.py")),
        ]
        forbidden_copy = re.compile(
            r"""(?:
                No\s+[^\n"'`]*yet\.\s*Press
                | 暂无[^\n"'`]*点击
                | 还没有[^\n"'`]*试试
                | 留空则在首次聊天中边聊边定
                | \bFeel\s+free\b
                | \bGet\s+started\b
                | 放心
                | 安全无忧
                | 二次元
                | 日系
                | 动漫风
                | 像素风
                | \banime\b
                | \bcartoon\b
                | \bpixel\s+art\b
            )""",
            re.IGNORECASE | re.VERBOSE,
        )
        violations: list[str] = []
        for path in copy_targets:
            self.assertTrue(path.is_file(), f"Missing copy audit target: {path}")
            raw = path.read_text(encoding="utf-8")
            cleaned = _strip_py_comments(raw) if path.suffix == ".py" else _strip_js_comments(raw)
            rel = path.relative_to(ROOT).as_posix()
            for lineno, line in enumerate(cleaned.splitlines(), 1):
                match = forbidden_copy.search(line)
                if match:
                    violations.append(f"{rel}:{lineno} ({match.group(0)!r}): {line.strip()}")
        self.assertEqual(violations, [], f"Interface copy violates AGENTS.md / #pr-copy:\n" + "\n".join(violations))

    # 6) Single-source UI components & clean page boundaries
    def test_single_source_ui_components_and_clean_page_boundaries(self):
        # Shared components are imported from their single canonical modules across the 5-page shell
        self.assertIn("./sash.js", _read("packages/app/ui/static/js/unified_shell.js"))
        self.assertIn("./sash.js", _read("packages/app/ui/static/js/talk.js"))
        self.assertIn("./sash.js", _read("packages/app/ui/static/js/calendar.js"))
        self.assertIn("./sash.js", _read("packages/app/ui/static/js/app.js"))

        self.assertIn("./agent_picker.js", _read("packages/app/ui/static/js/unified_shell.js"))
        self.assertIn("./agent_picker.js", _read("packages/app/ui/static/js/calendar.js"))

        self.assertIn("./models.js", _read("packages/app/ui/static/js/app.js"))
        self.assertIn("./models.js", _read("packages/app/ui/static/js/settings.js"))
        self.assertIn("./models.js", _read("packages/app/ui/static/js/partner_studio.js"))
        self.assertIn("../models.js", _read("packages/app/ui/static/js/pages/model.js"))

        # Clean page boundaries: Messages (Talk), Moments, and Calendar never mount
        # model pickers or work-space terminal/diff panels.
        forbidden_in_social_calendar = re.compile(
            r"(?:from\s+['\"]\./models\.js['\"]|openModelConfigPopover|modelPicker|term-panel|diff-panel)",
            re.IGNORECASE,
        )
        for rel in (
            "packages/app/ui/static/js/talk.js",
            "packages/app/ui/static/js/moments.js",
            "packages/app/ui/static/js/calendar.js",
        ):
            cleaned = _strip_js_comments(_read(rel))
            match = forbidden_in_social_calendar.search(cleaned)
            self.assertIsNone(
                match,
                f"{rel} violates clean page boundary by referencing {match.group(0) if match else ''}",
            )

    # 7) Unified CI registration in tools/dev_check.py
    def test_dev_check_registers_track_a_gates_and_clean_app(self):
        self.assertIn("app", dev_check.CLEAN_PACKAGES)
        self.assertIn("tui", dev_check.ALL_GROUPS)
        required_track_a_tests = (
            "test_a1_1_participant_auth_and_acl",
            "test_a1_2_app_capabilities_and_events",
            "test_a1_3_settings_ssot_contract",
            "test_a2_3_modules_workbench_api",
            "test_a6_1_tui_cli_ssot_sync",
            "test_a6_2_cross_surface_ssot_and_conventions",
        )
        for mod in required_track_a_tests:
            self.assertIn(mod, dev_check.CORE_TESTS, f"{mod} missing from dev_check.CORE_TESTS")
            self.assertIn(mod, dev_check.WINDOWS_CORE_TESTS, f"{mod} missing from dev_check.WINDOWS_CORE_TESTS")


if __name__ == "__main__":
    unittest.main()
