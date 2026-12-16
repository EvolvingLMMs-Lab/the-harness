"""Regression and contract tests for host-owned persistent previews:
1. Isolated loopback static directory preview server (MIME, relative paths, >512KB files,
   Range/206, security headers, strict traversal/symlink blocking, unmount cleanup).
2. Host-managed live preview services (lifecycle bound to Host, {port}/PORT, logs,
   name replacement, early-crash diagnostics, cross-platform process-tree cleanup with
   zero orphan processes on stop or host shutdown).
3. End-to-end `Life.open_preview` + L4 space/mode/authority guards + `/api/app/previews`
   and `/api/app/overview` integration.
"""
from __future__ import annotations

import http.client
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from harness_agent.memory.state import Identity
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import Life
from harness_agent.runtime.life_chats import MAINTENANCE
from harness_app import host as app_host
from harness_app import overview as app_overview
from harness_app import preview as app_preview


def _raw_http_get(port: int, raw_target: str, *, method: str = "GET", headers: dict | None = None):
    """Send a raw HTTP request preserving unnormalized path segments (`..`, `%2e%2e`, `\\`)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, raw_target, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, dict(resp.getheaders()), body
    finally:
        conn.close()


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def _can_create_symlinks(root: Path) -> bool:
    probe_target = root / "_sym_target.txt"
    probe_link = root / "_sym_link.txt"
    probe_target.write_text("ok", encoding="utf-8")
    try:
        probe_link.symlink_to(probe_target)
        return True
    except (OSError, NotImplementedError):
        return False
    finally:
        for p in (probe_link, probe_target):
            try:
                p.unlink()
            except OSError:
                pass


class TestStaticPreviewServer(unittest.TestCase):
    def test_static_mount_serves_relative_assets_large_files_range_and_security_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / "handbook"
            (site / "assets").mkdir(parents=True)
            (site / "sub").mkdir()
            (site / "empty_dir").mkdir()
            (site / "index.html").write_text(
                '<!doctype html><script type="module" src="./app.mjs"></script><img src="./assets/big.bin">',
                encoding="utf-8",
            )
            (site / "app.mjs").write_bytes(b"export const ok = true;\n")
            (site / "sub" / "index.html").write_text("<p>subpage</p>", encoding="utf-8")
            # > 600 KB file proves no 512 KB single-artifact cap.
            big_payload = b"0123456789ABCDEF" * (40 * 1024)
            (site / "assets" / "big.bin").write_bytes(big_payload)

            mgr = app_preview.PreviewManager(host_port=45123)
            try:
                mounted = mgr.mount_static(
                    identity="neon",
                    chat="main",
                    authorized_root=root,
                    target_path=site / "index.html",
                    source_path="workspace/handbook/index.html",
                    title="V2 Handbook",
                )
                self.assertEqual(mounted["kind"], "static")
                self.assertEqual(mounted["title"], "V2 Handbook")
                self.assertTrue(mounted["url"].startswith("http://127.0.0.1:"))
                self.assertNotIn(":45123/", mounted["url"])  # strict separate origin from host

                port = mgr.static_port
                self.assertIsNotNone(port)
                slug = mounted["url"].split("/s/")[1].split("/")[0]

                # Root HTML with strict headers and zero wildcard CORS
                status, hdrs, body = _raw_http_get(port, f"/s/{slug}/")
                self.assertEqual(status, 200)
                self.assertIn("text/html", hdrs.get("Content-Type", ""))
                self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
                self.assertEqual(hdrs.get("Cross-Origin-Resource-Policy"), "same-origin")
                self.assertIn("frame-ancestors 'self' http://127.0.0.1:45123", hdrs.get("Content-Security-Policy", ""))
                self.assertNotIn("Access-Control-Allow-Origin", hdrs)
                self.assertIn(b"./app.mjs", body)

                # ES module MIME type
                status, hdrs, body = _raw_http_get(port, f"/s/{slug}/app.mjs")
                self.assertEqual(status, 200)
                self.assertIn("text/javascript", hdrs.get("Content-Type", ""))
                self.assertEqual(body, b"export const ok = true;\n")

                # Directory without trailing slash redirects so relative paths resolve cleanly
                status, hdrs, _ = _raw_http_get(port, f"/s/{slug}/sub")
                self.assertEqual(status, 302)
                self.assertEqual(hdrs.get("Location"), f"/s/{slug}/sub/")
                status, _, body = _raw_http_get(port, f"/s/{slug}/sub/")
                self.assertEqual(status, 200)
                self.assertEqual(body, b"<p>subpage</p>")

                # Directory without index.html returns 404 (never directory listing)
                status, _, _ = _raw_http_get(port, f"/s/{slug}/empty_dir/")
                self.assertEqual(status, 404)

                # Large >512KB file + HTTP Range (206) + HEAD + out-of-range (416)
                status, hdrs, body = _raw_http_get(port, f"/s/{slug}/assets/big.bin")
                self.assertEqual(status, 200)
                self.assertEqual(len(body), len(big_payload))

                status, hdrs, body = _raw_http_get(
                    port,
                    f"/s/{slug}/assets/big.bin",
                    headers={"Range": "bytes=0-15"},
                )
                self.assertEqual(status, 206)
                self.assertEqual(body, b"0123456789ABCDEF")
                self.assertEqual(hdrs.get("Content-Range"), f"bytes 0-15/{len(big_payload)}")

                status, _, body = _raw_http_get(port, f"/s/{slug}/assets/big.bin", method="HEAD")
                self.assertEqual(status, 200)
                self.assertEqual(body, b"")

                status, _, _ = _raw_http_get(
                    port,
                    f"/s/{slug}/assets/big.bin",
                    headers={"Range": f"bytes={len(big_payload) + 10}-"},
                )
                self.assertEqual(status, 416)

                # POST is rejected
                status, _, _ = _raw_http_get(port, f"/s/{slug}/", method="POST")
                self.assertEqual(status, 405)

                # Re-mounting same root deduplicates cleanly
                again = mgr.mount_static(
                    identity="neon",
                    chat="main",
                    authorized_root=root,
                    target_path=site / "sub" / "index.html",
                    mount_root=site,
                    source_path="workspace/handbook/sub/index.html",
                )
                self.assertEqual(again["id"], mounted["id"])
                self.assertTrue(again["url"].endswith(f"/s/{slug}/sub/index.html"))

                # Unmount removes route immediately
                mgr.stop_preview(mounted["id"], identity="neon")
                status, _, _ = _raw_http_get(port, f"/s/{slug}/")
                self.assertEqual(status, 404)
            finally:
                mgr.close()

    def test_static_server_blocks_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "secret.txt"
            secret.write_text("TOP_SECRET", encoding="utf-8")
            auth_root = base / "workspace"
            site = auth_root / "site"
            site.mkdir(parents=True)
            (site / "index.html").write_text("<h1>Safe</h1>", encoding="utf-8")
            (site / "real.txt").write_text("ok", encoding="utf-8")

            mgr = app_preview.PreviewManager(host_port=45123)
            try:
                # Reject mounting outside authorized_root
                with self.assertRaises(PermissionError):
                    mgr.mount_static(
                        identity="neon",
                        chat="main",
                        authorized_root=auth_root,
                        target_path=secret,
                    )

                mounted = mgr.mount_static(
                    identity="neon",
                    chat="main",
                    authorized_root=auth_root,
                    target_path=site,
                )
                port = mgr.static_port
                slug = mounted["url"].split("/s/")[1].split("/")[0]

                # Raw & percent-encoded traversal and backslash escapes all return 403
                for bad_path in (
                    f"/s/{slug}/../secret.txt",
                    f"/s/{slug}/%2e%2e/secret.txt",
                    f"/s/{slug}/%2e%2e/%2e%2e/secret.txt",
                    f"/s/{slug}/..\\secret.txt",
                    f"/s/{slug}/%5csecret.txt",
                    f"/s/{slug}/real.txt%00.png",
                    f"/s/{slug}/C:/Windows/win.ini",
                ):
                    status, _, body = _raw_http_get(port, bad_path)
                    self.assertEqual(status, 403, f"expected 403 for {bad_path!r}, got {status}")
                    self.assertNotIn(b"TOP_SECRET", body)

                # Symlink escape defense (real OS symlink when permitted, plus simulated symlink check)
                if _can_create_symlinks(base):
                    escape_file = site / "leak.txt"
                    escape_file.symlink_to(secret)
                    status, _, body = _raw_http_get(port, f"/s/{slug}/leak.txt")
                    self.assertEqual(status, 403)
                    self.assertNotIn(b"TOP_SECRET", body)

                    escape_dir = auth_root / "linkdir"
                    escape_dir.symlink_to(base)
                    with self.assertRaises(PermissionError):
                        mgr.mount_static(
                            identity="neon",
                            chat="main",
                            authorized_root=auth_root,
                            target_path=escape_dir / "secret.txt",
                        )
                else:
                    orig_is_symlink = Path.is_symlink

                    def fake_is_symlink(self_path: Path) -> bool:
                        if self_path.name == "real.txt":
                            return True
                        return orig_is_symlink(self_path)

                    with patch.object(Path, "is_symlink", fake_is_symlink):
                        status, _, _ = _raw_http_get(port, f"/s/{slug}/real.txt")
                        self.assertEqual(status, 403)
                        with self.assertRaises(PermissionError):
                            mgr.mount_static(
                                identity="neon",
                                chat="main",
                                authorized_root=auth_root,
                                target_path=site / "real.txt",
                            )
            finally:
                mgr.close()


class TestManagedPreviewServiceLifecycle(unittest.TestCase):
    def test_managed_service_start_replace_logs_and_process_tree_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / "app"
            site.mkdir()
            (site / "index.html").write_text("<h1>Live Server</h1>", encoding="utf-8")

            # Parent script spawns a real child HTTP server on {port}, proving descendant tree kill!
            parent_script = site / "spawn_child_server.py"
            parent_script.write_text(
                "import os, subprocess, sys, time\n"
                "port = sys.argv[1]\n"
                "child = subprocess.Popen([sys.executable, '-m', 'http.server', port, '--bind', '127.0.0.1'])\n"
                "print(f'CHILD_PID={child.pid}', flush=True)\n"
                "try:\n"
                "    child.wait()\n"
                "finally:\n"
                "    child.terminate()\n",
                encoding="utf-8",
            )

            mgr = app_preview.PreviewManager(host_port=45123)
            try:
                svc = mgr.start_service(
                    identity="neon",
                    chat="main",
                    authorized_root=root,
                    cwd=site,
                    command=[sys.executable, str(parent_script), "{port}"],
                    name="demo-dev",
                    title="Demo Dev",
                    ready_timeout=10.0,
                )
                self.assertEqual(svc["kind"], "service")
                self.assertTrue(svc["alive"])
                port1 = svc["port"]
                self.assertTrue(_port_open(port1))

                with urllib.request.urlopen(svc["url"], timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Live Server", resp.read())

                # Wait briefly for CHILD_PID line to flush into rolling logs
                deadline = time.monotonic() + 3.0
                logs_res = {"logs": []}
                while time.monotonic() < deadline:
                    logs_res = mgr.get_logs(svc["id"], identity="neon")
                    if any("CHILD_PID=" in line for line in logs_res["logs"]):
                        break
                    time.sleep(0.05)
                self.assertTrue(any("CHILD_PID=" in line for line in logs_res["logs"]))

                # Cross-identity stop/logs are denied
                with self.assertRaises(ValueError):
                    mgr.stop_preview(svc["id"], identity="other-bot")
                with self.assertRaises(ValueError):
                    mgr.get_logs(svc["id"], identity="other-bot")

                # Replacing same name cleanly terminates the prior process tree and frees its port
                svc2 = mgr.start_service(
                    identity="neon",
                    chat="main",
                    authorized_root=root,
                    cwd=site,
                    command=[sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1"],
                    name="demo-dev",
                    title="Demo Dev v2",
                    ready_timeout=10.0,
                )
                self.assertNotEqual(svc2["id"], svc["id"])
                port2 = svc2["port"]
                self.assertTrue(_port_open(port2))

                # Old child server on port1 MUST be dead (zero orphan child process!)
                wait_until = time.monotonic() + 3.0
                while time.monotonic() < wait_until and _port_open(port1):
                    time.sleep(0.05)
                self.assertFalse(_port_open(port1), "replaced service leaked orphan child process on port1")

                # Early-crashing command fails fast with diagnostic output and leaks no entry
                with self.assertRaises(ValueError) as ctx:
                    mgr.start_service(
                        identity="neon",
                        chat="main",
                        authorized_root=root,
                        cwd=site,
                        command=[sys.executable, "-c", "import sys; print('boom_stderr', flush=True); sys.exit(3)"],
                        name="bad-cmd",
                        ready_timeout=5.0,
                    )
                self.assertIn("boom_stderr", str(ctx.exception))
                self.assertEqual(len(mgr.list_previews(identity="neon")["services"]), 1)

                # Closing manager (simulating HostServer exit) terminates all remaining services
                mgr.close()
                wait_until = time.monotonic() + 3.0
                while time.monotonic() < wait_until and _port_open(port2):
                    time.sleep(0.05)
                self.assertFalse(_port_open(port2), "mgr.close() left managed preview server listening")
            finally:
                mgr.close()


class TestLifeOpenPreviewAndAppHostApi(unittest.TestCase):
    def test_life_open_preview_static_and_service_survive_session_close_and_enforce_l4(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside_secret"
            outside.mkdir()
            (outside / "index.html").write_text("<h1>Outside</h1>", encoding="utf-8")

            identity = Identity("neon", root=root / "agents")
            ws = identity.workspace_dir(create=True)
            site = ws / "v2-handbook"
            site.mkdir(parents=True)
            (site / "index.html").write_text("<h1>Handbook</h1>", encoding="utf-8")

            fake_server = SimpleNamespace(server_address=("127.0.0.1", 45999), background={})
            bg_service = app_host.background(fake_server)
            fake_server.background["app"] = bg_service

            def preview_handler(*, op="list", identity=None, chat=None, **kwargs):
                return app_preview.agent_preview(fake_server, op=op, identity=identity, chat=chat, **kwargs)

            life = Life(identity, model=lambda: SimpleNamespace(), preview_handler=preview_handler)
            try:
                # 1. Host-direct static preview via `path`
                res = life.open_preview("main", {"path": "workspace/v2-handbook/index.html", "title": "V2 Handbook"})
                self.assertTrue(res["ok"])
                self.assertEqual(res["preview_kind"], "static")
                self.assertEqual(res["path"], "workspace/v2-handbook/index.html")
                static_url = res["url"]

                # Simulate model/ACP session teardown & recreation — static preview stays 100% live!
                sess = life._session("main")
                sess.close()
                with urllib.request.urlopen(static_url, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Handbook", resp.read())

                # Preview card persisted with path for post-restart re-mounting
                recs = [r for r in Chats(identity).read("main") if r.get("event") == "preview"]
                self.assertEqual(len(recs), 1)
                self.assertEqual(recs[0]["preview_kind"], "static")
                self.assertEqual(recs[0]["path"], "workspace/v2-handbook/index.html")

                # 2. Host-managed live service via `command`
                svc_res = life.open_preview(
                    "main",
                    {
                        "command": [sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1"],
                        "cwd": "workspace/v2-handbook",
                        "name": "handbook-dev",
                        "title": "Handbook Dev",
                    },
                )
                self.assertTrue(svc_res["ok"])
                self.assertEqual(svc_res["preview_kind"], "service")
                svc_port = svc_res["port"]
                self.assertTrue(_port_open(svc_port))

                # Survives session recycle
                life._session("main").close()
                with urllib.request.urlopen(svc_res["url"], timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn(b"Handbook", resp.read())

                # List & logs work via `op`
                listed = life.open_preview("main", {"op": "list"})
                self.assertTrue(listed["ok"])
                self.assertEqual(len(listed["static"]), 1)
                self.assertEqual(len(listed["services"]), 1)

                # 3. L4 safety boundaries
                # 3a. Outside authorized spaces blocked for BOTH static and service
                with self.assertRaises(ValueError):
                    life.open_preview("main", {"path": str(outside / "index.html")})
                with self.assertRaises(ValueError):
                    life.open_preview(
                        "main",
                        {
                            "command": [sys.executable, "-m", "http.server", "{port}"],
                            "cwd": str(outside),
                        },
                    )

                # 3b. `plan` mode blocks starting managed service, while allowing read-only static preview
                life.chats.update("main", mode="plan")
                with self.assertRaises(ValueError):
                    life.open_preview(
                        "main",
                        {
                            "command": [sys.executable, "-m", "http.server", "{port}"],
                            "cwd": "workspace/v2-handbook",
                        },
                    )
                plan_static = life.open_preview("main", {"path": "workspace/v2-handbook"})
                self.assertTrue(plan_static["ok"])

                # 3c. `ask` mode blocks unapproved managed service start
                life.chats.update("main", mode="ask")
                with self.assertRaises(ValueError):
                    life.open_preview(
                        "main",
                        {
                            "command": [sys.executable, "-m", "http.server", "{port}"],
                            "cwd": "workspace/v2-handbook",
                        },
                    )
                life.chats.update("main", mode="auto")

                # 3d. Maintenance lane and non-owner authority denied
                self.assertIn("error", life.open_preview(MAINTENANCE, {"op": "list"}))
                life.levels["other-chat"] = "other"
                self.assertIn("error", life.open_preview("other-chat", {"path": "workspace/v2-handbook"}))

                # 4. `/api/app/previews` and `/api/app/overview` integration
                fake_agent_bg = SimpleNamespace(life=lambda name: life if name == "neon" else None)
                fake_server.background["agent"] = fake_agent_bg
                id_row = {"id": "neon", "folder": str(identity.directory), "current": True}
                with patch.object(app_host, "_identity_row", return_value=id_row):
                    api_list = app_host.previews(fake_server, {"identity": "neon", "action": "list"})
                    self.assertEqual(len(api_list["services"]), 1)
                    self.assertEqual(len(api_list["static"]), 1)

                    snap = app_overview.overview(fake_server, {"identity": "neon", "chat": "main"})
                    self.assertEqual(len(snap["previews"]), 1)
                    self.assertEqual(snap["previews"][0]["id"], svc_res["id"])

                    # Mount via HTTP API (e.g. post-restart preview card click)
                    remount = app_host.previews(
                        fake_server,
                        {"identity": "neon", "chat": "main", "action": "mount", "path": "workspace/v2-handbook/index.html"},
                    )
                    self.assertTrue(remount["ok"])
                    self.assertEqual(remount["preview"]["id"], res["id"])

                    # Stop via HTTP API kills service immediately
                    stopped = app_host.previews(
                        fake_server,
                        {"identity": "neon", "action": "stop", "id": svc_res["id"]},
                    )
                    self.assertTrue(stopped["stopped"])
                    wait_until = time.monotonic() + 3.0
                    while time.monotonic() < wait_until and _port_open(svc_port):
                        time.sleep(0.05)
                    self.assertFalse(_port_open(svc_port))
            finally:
                bg_service.close()
                life.close()


if __name__ == "__main__":
    unittest.main()
