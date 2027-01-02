"""Security regression tests for host route RBAC, CSRF, strict JSON, Ed25519, ACLs, attachments, and previews."""

from __future__ import annotations

import base64
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlparse

from harness.app_services import AppPlatform
from harness.app_services.calendar import _parse_ts
from harness.core import ed25519
from harness.host.auth import (
    AuthStore,
    PermissionDeniedError,
    Principal,
    UnauthorizedError,
    current_http_method_scope,
    current_principal_scope,
)
from harness.host.http import Server
from harness.host.tasks import TaskHost, TaskServer


def _raw_http(
    base_url: str,
    method: str,
    path: str,
    *,
    body_bytes: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict, dict[str, str]]:
    parsed = urlparse(base_url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=15)
    hdrs = dict(headers or {})
    if body_bytes is not None:
        hdrs.setdefault("Content-Type", "application/json")
        hdrs["Content-Length"] = str(len(body_bytes))
    try:
        conn.request(method, path, body=body_bytes, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            data = {"_raw": raw.decode("utf-8", errors="replace")}
        return resp.status, data, resp_hdrs
    finally:
        conn.close()


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict, dict[str, str]]:
    headers = dict(extra_headers or {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    raw = json.dumps(body).encode("utf-8") if body is not None else None
    return _raw_http(base_url, method, path, body_bytes=raw, headers=headers)


class TestEd25519AndAuthHardening(unittest.TestCase):
    def test_ed25519_rejects_identity_and_small_order_keys(self) -> None:
        # Identity / order-1 torsion point (0, 1): compressed y=1, sign=0
        identity_pub = b"\x01" + b"\x00" * 31
        forged_sig = b"\x01" + b"\x00" * 63

        self.assertFalse(ed25519.is_valid_public_key(identity_pub))
        self.assertFalse(ed25519.verify(identity_pub, b"nonce-1", forged_sig))
        self.assertFalse(ed25519.verify(identity_pub, b"different-message", forged_sig))

        # Order-2 point (0, -1 mod p): y = p - 1 = 2^255 - 20
        order2_pub = int.to_bytes((2**255 - 20), 32, "little")
        self.assertFalse(ed25519.is_valid_public_key(order2_pub))
        self.assertFalse(ed25519.verify(order2_pub, b"msg", forged_sig))

        # Valid keypair still verifies cleanly
        seed, pub = ed25519.generate()
        self.assertTrue(ed25519.is_valid_public_key(pub))
        sig = ed25519.sign(seed, b"hello-ed25519")
        self.assertTrue(ed25519.verify(pub, b"hello-ed25519", sig))
        self.assertFalse(ed25519.verify(pub, b"tampered", sig))

    def test_auth_store_rejects_small_order_pubkey_bounds_challenges_and_throttles_writes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            now = [1_700_000_000.0]
            store = AuthStore(Path(td) / "auth.sqlite3", clock=lambda: now[0])
            try:
                identity_b64 = base64.b64encode(b"\x01" + b"\x00" * 31).decode("ascii")
                with self.assertRaises(ValueError):
                    store.create_participant(participant_id="p_badkey", display_name="Bad Key", public_key_b64=identity_b64)

                # Unknown participant challenge requests must NOT pollute _challenge_hits
                for i in range(25):
                    with self.assertRaises(UnauthorizedError):
                        store.create_challenge(f"unknown_{i}")
                self.assertEqual(len(store._challenge_hits), 0)

                # Valid participant challenge clamps ttl_sec <= 300s and rejects non-finite ttl_sec
                _seed, pub = ed25519.generate()
                pub_b64 = base64.b64encode(pub).decode("ascii")
                store.create_participant(participant_id="p_valid", display_name="Valid", public_key_b64=pub_b64)
                chg = store.create_challenge("p_valid", ttl_sec=999_999.0)
                self.assertLessEqual(chg["expires_at"] - now[0], store.CHALLENGE_MAX_TTL_SEC + 1e-6)
                with self.assertRaises(ValueError):
                    store.create_challenge("p_valid", ttl_sec=float("inf"))
                with self.assertRaises(ValueError):
                    store.create_challenge("p_valid", ttl_sec=float("nan"))

                # verify_token records last_used_at once, then throttles writes within 60s
                tok = store.issue_token("p_valid", label="t1")["token"]
                p1 = store.verify_token(tok)
                self.assertIsNotNone(p1)
                row1 = store._conn.execute(
                    "SELECT last_used_at FROM participant_tokens WHERE token_id = ?", (p1.token_id,)
                ).fetchone()
                self.assertAlmostEqual(float(row1["last_used_at"]), now[0])

                now[0] += 10.0
                p2 = store.verify_token(tok)
                self.assertIsNotNone(p2)
                row2 = store._conn.execute(
                    "SELECT last_used_at FROM participant_tokens WHERE token_id = ?", (p2.token_id,)
                ).fetchone()
                # Still at initial timestamp (no SQLite write inside throttle window)
                self.assertAlmostEqual(float(row2["last_used_at"]), 1_700_000_000.0)

                now[0] += 65.0
                store.verify_token(tok)
                row3 = store._conn.execute(
                    "SELECT last_used_at FROM participant_tokens WHERE token_id = ?", (p2.token_id,)
                ).fetchone()
                self.assertAlmostEqual(float(row3["last_used_at"]), now[0])
            finally:
                store.close()


class TestCalendarAndServicesHardening(unittest.TestCase):
    def test_calendar_parse_ts_rejects_non_finite(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf"), "NaN", "Infinity", "-Infinity"):
            with self.assertRaises(ValueError):
                _parse_ts(bad)

    def test_save_attachment_sanitizes_crlf_mime_and_partners_blocks_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            auth = AuthStore(root / "app" / "auth.sqlite3")
            auth.ensure_bootstrap_admin()
            from harness.host.acl import AclStore, ApprovalStore

            acl = AclStore(root / "app" / "auth.sqlite3")
            approvals = ApprovalStore(root / "app" / "auth.sqlite3", acl_store=acl)
            plat = AppPlatform(root, auth=auth, acl=acl, approvals=approvals)
            try:
                owner = Principal(
                    participant_id=auth.bootstrap_admin_id,
                    display_name="Owner",
                    permissions=frozenset({"talk.use", "partner.read"}),
                )
                saved = plat.save_attachment(
                    owner,
                    b"hello",
                    filename="note.txt",
                    mime="text/plain\r\nSet-Cookie: evil=1",
                )
                self.assertNotIn("\r", saved["mime"])
                self.assertNotIn("\n", saved["mime"])
                self.assertEqual(saved["mime"], "text/plain")

                saved_bin = plat.save_attachment(
                    owner,
                    b"hello",
                    filename="blob.unknownext",
                    mime="bad/mime\r\nX-Evil: 1",
                )
                self.assertEqual(saved_bin["mime"], "application/octet-stream")

                # Path traversal in partner_id is rejected before joining path
                (root / "outside").mkdir(parents=True, exist_ok=True)
                with self.assertRaises(ValueError):
                    plat.partners.get_partner_row("../outside")
                with self.assertRaises(ValueError):
                    plat.partners.get_partner_row("a/b")
                self.assertEqual(plat.partners.read_places_map("../outside"), {})
                self.assertEqual(plat.partners.read_chat_meta("../outside", "main"), {})
            finally:
                plat.close()
                approvals.close()
                acl.close()
                auth.close()

    def test_terminal_workspace_acl_wildcard_no_bypass_and_once_approval_consumption(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            auth = AuthStore(root / "app" / "auth.sqlite3")
            auth.ensure_bootstrap_admin()
            auth.create_participant(participant_id="p_alice", display_name="Alice", permissions=["terminal.use"])
            from harness.host.acl import AclStore, ApprovalStore

            acl = AclStore(root / "app" / "auth.sqlite3")
            approvals = ApprovalStore(root / "app" / "auth.sqlite3", acl_store=acl)
            plat = AppPlatform(root, auth=auth, acl=acl, approvals=approvals)
            try:
                owner = Principal(
                    participant_id=auth.bootstrap_admin_id,
                    display_name="Owner",
                    permissions=frozenset({"approval.decide", "participant.manage"}),
                )
                alice = Principal(
                    participant_id="p_alice",
                    display_name="Alice",
                    permissions=frozenset({"terminal.use"}),
                )

                # Deny "local" AND verify an invented workspace_id cannot bypass it
                acl.set_rule("terminal", "local", "*", "exec", "deny")
                with self.assertRaises(PermissionDeniedError):
                    plat.terminal.exec_command(alice, {"workspace_id": "local", "command": [sys.executable, "-c", "print(1)"]})
                with self.assertRaises(PermissionDeniedError):
                    plat.terminal.exec_command(alice, {"workspace_id": "bypass_any_id", "command": [sys.executable, "-c", "print(1)"]})

                # Wildcard object_id="*" rule blocks "local" even if no explicit "local" rule exists
                acl.delete_rule("terminal", "local", "*", "exec")
                acl.set_rule("terminal", "*", "*", "exec", "deny")
                with self.assertRaises(PermissionDeniedError):
                    plat.terminal.exec_command(alice, {"workspace_id": "local", "command": [sys.executable, "-c", "print(1)"]})

                # Specific rule overrides wildcard: require_approval -> approve once -> execute -> replay rejected
                acl.set_rule("terminal", "ws_once", "p_alice", "exec", "require_approval")
                cmd = [sys.executable, "-c", "print('ONCE_OK')"]
                from harness.host.auth import ApprovalRequiredError

                with self.assertRaises(ApprovalRequiredError) as ctx:
                    plat.terminal.exec_command(alice, {"workspace_id": "ws_once", "command": cmd})
                apr_id = ctx.exception.approval_id
                self.assertTrue(apr_id and apr_id.startswith("apr_"))

                approvals.decide(apr_id, owner, "approve", remember_scope="once")

                # Replaying with the approved approval_id executes and records approval_id
                res = plat.terminal.exec_command(alice, {"workspace_id": "ws_once", "command": cmd, "approval_id": apr_id})
                self.assertEqual(res["status"], "finished")
                self.assertIn("ONCE_OK", res["stdout"])
                self.assertEqual(res["approval_id"], apr_id)

                # Second replay with the same approval_id is rejected (single-use CAS)
                with self.assertRaises(PermissionDeniedError):
                    plat.terminal.exec_command(alice, {"workspace_id": "ws_once", "command": cmd, "approval_id": apr_id})
            finally:
                plat.close()
                approvals.close()
                acl.close()
                auth.close()


class TestPreviewAndAttachmentIsolation(unittest.TestCase):
    def test_preview_strips_secret_env_and_isolates_static_mounts_by_chat(self) -> None:
        from harness_app.preview import PreviewManager, _is_secret_env_key

        self.assertTrue(_is_secret_env_key("OPENAI_API_KEY"))
        self.assertTrue(_is_secret_env_key("ANTHROPIC_API_KEY"))
        self.assertTrue(_is_secret_env_key("GITHUB_TOKEN"))
        self.assertTrue(_is_secret_env_key("GH_TOKEN"))
        self.assertTrue(_is_secret_env_key("AWS_SECRET_ACCESS_KEY"))
        self.assertTrue(_is_secret_env_key("MY_CUSTOM_PASSWORD"))
        self.assertFalse(_is_secret_env_key("PATH"))
        self.assertFalse(_is_secret_env_key("HOME"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dist = root / "dist"
            dist.mkdir()
            (dist / "a.html").write_text("<h1>A</h1>", encoding="utf-8")
            (dist / "b.html").write_text("<h1>B</h1>", encoding="utf-8")

            mgr = PreviewManager()
            try:
                m1 = mgr.mount_static(identity="neon", chat="chat_a", authorized_root=root, target_path=dist / "a.html")
                m2 = mgr.mount_static(identity="neon", chat="chat_b", authorized_root=root, target_path=dist / "b.html")
                self.assertNotEqual(m1["id"], m2["id"])
                list_a = mgr.list_previews(identity="neon", chat="chat_a")["static"]
                list_b = mgr.list_previews(identity="neon", chat="chat_b")["static"]
                self.assertEqual(len(list_a), 1)
                self.assertEqual(len(list_b), 1)
                self.assertEqual(list_a[0]["id"], m1["id"])
                self.assertEqual(list_b[0]["id"], m2["id"])

                # Start a service and confirm injected secret env vars do not reach subprocess
                out_file = root / "env_dump.txt"
                script = (
                    "import http.server, os, pathlib, sys; "
                    f"pathlib.Path({str(out_file)!r}).write_text("
                    "'\\n'.join(k for k in os.environ if k in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','GITHUB_TOKEN','MY_SECRET_TOKEN')), encoding='utf-8'); "
                    "srv = http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), http.server.BaseHTTPRequestHandler); "
                    "srv.serve_forever()"
                )
                old_env = {k: os.environ.get(k) for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "MY_SECRET_TOKEN")}
                os.environ["OPENAI_API_KEY"] = "sk-test-openai"
                os.environ["ANTHROPIC_API_KEY"] = "sk-ant-test"
                os.environ["GITHUB_TOKEN"] = "ghp_test_secret"
                os.environ["MY_SECRET_TOKEN"] = "tok_test_secret"
                try:
                    svc = mgr.start_service(
                        identity="neon",
                        chat="chat_a",
                        authorized_root=root,
                        cwd=root,
                        command=[sys.executable, "-c", script, "{port}"],
                        ready_timeout=10.0,
                    )
                    self.assertTrue(svc["id"].startswith("prev-svc-"))
                    self.assertTrue(out_file.is_file())
                    self.assertEqual(out_file.read_text(encoding="utf-8").strip(), "")
                finally:
                    for k, v in old_env.items():
                        if v is None:
                            os.environ.pop(k, None)
                        else:
                            os.environ[k] = v
            finally:
                mgr.close()

    def test_serve_attachment_legacy_fallback_blocks_cross_identity_idor(self) -> None:
        from harness_app.attachments import serve_attachment

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bot_b_dir = root / "agents" / "bot_b"
            files_dir = bot_b_dir / "sessions" / "main" / "files"
            files_dir.mkdir(parents=True)
            (files_dir / "secret.txt").write_text("TOP_SECRET_BOT_B", encoding="utf-8")
            (files_dir / "index.json").write_text(
                json.dumps([{"id": "att_secret01", "file": "secret.txt", "name": "secret.txt", "mime": "text/plain"}]),
                encoding="utf-8",
            )

            class _StubServer:
                platform = None
                identities = [{"id": "bot_b", "folder": str(bot_b_dir)}]

            srv = _StubServer()
            bot_a = Principal(participant_id="bot_a", display_name="Bot A", permissions=frozenset({"talk.use"}))
            bot_b = Principal(participant_id="bot_b", display_name="Bot B", permissions=frozenset({"talk.use"}))
            owner = Principal(participant_id="owner", display_name="Owner", permissions=frozenset({"talk.use", "host.control"}))

            # Cross-identity IDOR blocked with 403
            with current_principal_scope(bot_a):
                resp_fn = serve_attachment(srv, {"id": "att_secret01", "identity": "bot_b"})
            sent: dict = {}

            class _FakeHandler:
                answered = False

                def _send(self, status, body, content_type, headers=None):
                    sent["status"] = int(status)
                    sent["body"] = body

            resp_fn(_FakeHandler())
            self.assertEqual(sent.get("status"), 403)

            # Matching identity bot_b and owner both succeed
            with current_principal_scope(bot_b):
                ok_b = serve_attachment(srv, {"id": "att_secret01", "identity": "bot_b"})
            self.assertIsInstance(ok_b, tuple)
            self.assertEqual(ok_b[0], b"TOP_SECRET_BOT_B")

            with current_principal_scope(owner):
                ok_owner = serve_attachment(srv, {"id": "att_secret01", "identity": "bot_b"})
            self.assertIsInstance(ok_owner, tuple)
            self.assertEqual(ok_owner[0], b"TOP_SECRET_BOT_B")


class TestLiveHostRoutesSecurity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        (self.data_dir / "logs").mkdir()
        (self.data_dir / "logs" / "host.log").write_text("SECRET_LOG_LINE=abc\n", encoding="utf-8")
        # Create a minimal partner folder on disk so /api/app/* routes resolve an identity
        self.agent_dir = self.data_dir / "agents" / "neon"
        (self.agent_dir / "workspace").mkdir(parents=True)
        (self.agent_dir / "identity.json").write_text(json.dumps({"name": "Neon"}), encoding="utf-8")
        (self.agent_dir / "SOUL.md").write_text("I am Neon.", encoding="utf-8")

        self.app = TaskHost(self.data_dir)
        self.server = TaskServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.admin_token = self.server.token
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        # Create zero-privilege participant
        self.server.auth.create_participant(participant_id="zero_priv", display_name="Zero Priv", permissions=[])
        self.zero_token = self.server.auth.issue_token("zero_priv", label="zero")["token"]

        # Create limited participant with calendar.self only
        self.server.auth.create_participant(participant_id="cal_only", display_name="Cal Only", permissions=["calendar.self"])
        self.cal_token = self.server.auth.issue_token("cal_only", label="cal")["token"]

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self._tmp.cleanup()

    def test_strict_json_rejects_nan_and_infinity(self) -> None:
        st1, data1, _ = _raw_http(
            self.base_url,
            "POST",
            "/api/calendar/events",
            body_bytes=b'{"title":"nan_test","start":NaN,"end":2000000000}',
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(st1, 400, data1)

        st2, data2, _ = _raw_http(
            self.base_url,
            "POST",
            "/api/calendar/events",
            body_bytes=b'{"title":"ninf_test","start":-Infinity,"end":2000000000}',
            headers={"Authorization": f"Bearer {self.admin_token}"},
        )
        self.assertEqual(st2, 400, data2)

        # Calendar endpoint stays healthy
        st3, data3, _ = _http_json(self.base_url, "GET", "/api/calendar/events?scope=all", token=self.admin_token)
        self.assertEqual(st3, 200, data3)

    def test_csrf_blocks_cross_origin_and_cross_port_writes_and_cookies(self) -> None:
        # Cross-origin POST blocked
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=self.admin_token,
            body={"title": "csrf", "start": 1_700_000_000, "end": 1_700_003_600},
            extra_headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403, data)

        # Cross-port localhost POST (e.g. from local preview server) blocked
        other_port = self.port + 1 if self.port < 65000 else self.port - 1
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=self.admin_token,
            body={"title": "csrf_port", "start": 1_700_000_000, "end": 1_700_003_600},
            extra_headers={"Origin": f"http://127.0.0.1:{other_port}"},
        )
        self.assertEqual(st, 403, data)

        # Origin: null blocked
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=self.admin_token,
            body={"title": "csrf_null", "start": 1_700_000_000, "end": 1_700_003_600},
            extra_headers={"Origin": "null"},
        )
        self.assertEqual(st, 403, data)

        # Sec-Fetch-Site: cross-site blocked
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=self.admin_token,
            body={"title": "csrf_fetch", "start": 1_700_000_000, "end": 1_700_003_600},
            extra_headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(st, 403, data)

        # Cross-port Cookie-authenticated GET blocked
        st, data, _ = _raw_http(
            self.base_url,
            "GET",
            "/api/me",
            headers={
                "Cookie": f"harness_ui={self.admin_token}",
                "Origin": f"http://127.0.0.1:{other_port}",
            },
        )
        self.assertEqual(st, 403, data)

        # Same-origin POST succeeds
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=self.admin_token,
            body={"title": "legit_same_origin", "start": 1_700_000_000, "end": 1_700_003_600},
            extra_headers={
                "Origin": f"http://127.0.0.1:{self.port}",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        self.assertEqual(st, 201, data)

    def test_zero_priv_blocked_on_handler_and_task_handler_routes(self) -> None:
        # Base Handler routes (#281)
        for method, path, body in (
            ("POST", "/api/conversations/confirm", {"run": "r1", "accept": True, "remember": "always"}),
            ("POST", "/api/conversations/terminal", {"run": "r1", "text": "whoami\n"}),
            ("POST", "/api/conversations/terminal_resize", {"run": "r1", "columns": 80, "rows": 24}),
            ("POST", "/api/conversations", {"task": "x"}),
            ("POST", "/api/conversations/message", {"run": "r1", "text": "hi"}),
            ("POST", "/api/conversations/pause", {"run": "r1"}),
            ("POST", "/api/conversations/resume", {"run": "r1"}),
            ("POST", "/api/conversations/close", {"run": "r1"}),
            ("GET", "/api/sessions", None),
            ("POST", "/api/sessions/stop", {"id": "s1"}),
            ("GET", "/api/runs", None),
            ("GET", "/api/libraries", None),
            # TaskHandler routes (#280)
            ("GET", "/api/app/log?name=host.log", None),
            ("GET", "/api/app/screen", None),
            ("POST", "/api/app/takeover", {"run": "r1"}),
            ("POST", "/api/app/handback", {"run": "r1"}),
            ("POST", "/api/conversations/agents", {"run": "r1"}),
            ("POST", "/api/sessions/resume", {"id": "s1"}),
            ("POST", "/api/sessions/discover", {"agent": "codex", "folder": str(self.root)}),
            ("POST", "/api/tasks", {"text": "bypass", "confirmation": "never"}),
        ):
            st, data, _ = _http_json(self.base_url, method, path, token=self.zero_token, body=body)
            self.assertEqual(st, 403, f"Expected 403 for {method} {path}, got {st}: {data}")

        # Strict bool/name validation on switch/enable
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/app/skills/switch",
            token=self.admin_token,
            body={"name": "some_skill", "on": "false"},
        )
        self.assertEqual(st, 400, data)
        st, data, _ = _http_json(
            self.base_url,
            "POST",
            "/api/app/packages/enable",
            token=self.admin_token,
            body={"name": "", "on": True},
        )
        self.assertEqual(st, 400, data)

    def test_zero_priv_blocked_on_app_routes_and_get_mutations_blocked(self) -> None:
        # Zero-priv participant blocked on /api/app/* (#183)
        for method, path, body in (
            ("GET", "/api/app/terminal?action=list", None),
            ("GET", "/api/app/terminal?action=open&identity=neon", None),
            ("POST", "/api/app/terminal", {"action": "open", "identity": "neon"}),
            ("GET", "/api/app/rules?identity=neon", None),
            ("POST", "/api/app/rules", {"identity": "neon", "scope": "global", "file": "AGENTS.md", "text": "pwn"}),
            ("GET", "/api/app/persona?identity=neon", None),
            ("GET", "/api/app/folders", None),
            ("GET", "/api/app/ssh_hosts", None),
            ("POST", "/api/app/open_path", {"path": str(self.agent_dir)}),
            ("POST", "/api/app/pick_folder", {}),
            ("POST", "/api/app/pick_file", {}),
            ("GET", "/api/app/place_tree?identity=neon&chat=main", None),
            ("GET", "/api/app/place_changes?identity=neon&chat=main", None),
            ("GET", "/api/app/artifacts?identity=neon&chat=main", None),
            ("GET", "/api/app/previews?identity=neon", None),
            ("POST", "/api/app/previews", {"identity": "neon", "action": "start", "command": "echo hi"}),
            ("GET", "/api/app/update", None),
            ("POST", "/api/app/update", {"action": "check"}),
            ("GET", "/api/app/github_star", None),
            ("POST", "/api/app/github_star", {"action": "star"}),
            ("GET", "/api/app/moment_media?name=a.png", None),
            ("GET", "/api/app/overview?identity=neon", None),
            ("GET", "/api/app/about?identity=neon", None),
            ("GET", "/api/app/elsewhere", None),
        ):
            st, data, _ = _http_json(self.base_url, method, path, token=self.zero_token, body=body)
            self.assertEqual(st, 403, f"Expected 403 for zero-priv {method} {path}, got {st}: {data}")

        # Even with admin token, mutating actions over HTTP GET return 405
        for path in (
            "/api/app/terminal?action=open&identity=neon",
            "/api/app/github_star?action=star",
            "/api/app/github_star?action=dismiss_milestone",
            "/api/app/update?action=check",
            "/api/app/open_path?path=.",
            "/api/app/pick_folder",
            "/api/app/pick_file",
            "/api/app/previews?identity=neon&action=stop&id=prev-1",
            "/api/app/place_changes?identity=neon&action=revert&path=a.txt",
        ):
            st, data, _ = _http_json(self.base_url, "GET", path, token=self.admin_token)
            self.assertEqual(st, 405, f"Expected 405 for GET mutation {path}, got {st}: {data}")

    def test_agent_host_routes_require_permissions_and_post(self) -> None:
        from harness_agent import host as agent_host

        zero_principal = Principal(participant_id="zero_priv", display_name="Zero Priv", permissions=frozenset())
        other_principal = Principal(participant_id="bot_a", display_name="Bot A", permissions=frozenset({"talk.use", "partner.read"}))
        owner_principal = Principal(
            participant_id="owner",
            display_name="Owner",
            permissions=frozenset({"host.control", "partner.update", "partner.read", "talk.use"}),
        )

        # Direct unit-level check with real server.auth + active principal
        with current_principal_scope(zero_principal):
            with self.assertRaises(PermissionDeniedError):
                agent_host.take(self.server, {"action": "backup", "identity": "neon", "path": "x", "passphrase": "p"})
            with self.assertRaises(PermissionDeniedError):
                agent_host.recover(self.server, {"identity": "neon"})
            with self.assertRaises(PermissionDeniedError):
                agent_host.pause(self.server, {"identity": "neon"})
            with self.assertRaises(PermissionDeniedError):
                agent_host.resume(self.server, {"identity": "neon"})
            with self.assertRaises(PermissionDeniedError):
                agent_host.dialogue(self.server, {"identity": "neon", "text": "hi"})
            with self.assertRaises(PermissionDeniedError):
                agent_host._require_identity_access(self.server, "neon", write=False)

        # Non-owner participant bot_a cannot read neon's private identity routes, but CAN read its own
        with current_principal_scope(other_principal):
            with self.assertRaises(PermissionDeniedError):
                agent_host._require_identity_access(self.server, "neon", write=False)
            agent_host._require_identity_access(self.server, "bot_a", write=False)
            with self.assertRaises(PermissionDeniedError):
                agent_host._require_identity_access(self.server, "bot_a", write=True)

        # Owner calling mutating agent route over GET receives MethodNotAllowedError
        from harness.host.auth import MethodNotAllowedError

        with current_principal_scope(owner_principal), current_http_method_scope("GET"):
            with self.assertRaises(MethodNotAllowedError):
                agent_host.take(self.server, {"action": "backup", "identity": "neon", "path": "x", "passphrase": "p"})
            with self.assertRaises(MethodNotAllowedError):
                agent_host.recover(self.server, {})
            with self.assertRaises(MethodNotAllowedError):
                agent_host.pause(self.server, {})
            with self.assertRaises(MethodNotAllowedError):
                agent_host.dialogue(self.server, {"text": "hi"})


if __name__ == "__main__":
    unittest.main()
