"""Regression tests for unified `agents/` directory SSOT when HARNESS_DATA != HARNESS_HOME."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from harness.host.server import HostServer
from harness.host.tasks import TaskHost


def _http_json(base: str, token: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return int(exc.code), payload


class TestAgentsDirSSOT(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="test_agents_ssot_")
        root = Path(self._tmp.name)
        self.data_dir = (root / "harness_data").resolve()
        self.home_dir = (root / "harness_home").resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self._prev_data = os.environ.get("HARNESS_DATA")
        self._prev_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

        self.host = TaskHost(self.data_dir)
        self.srv = HostServer(("127.0.0.1", 0), self.host)
        self.srv.start_background()
        self.port = int(self.srv.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self.tok = self.srv.token
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        try:
            for service in reversed(list(self.srv.background.values())):
                try:
                    service.close()
                except Exception:
                    pass
            self.srv.shutdown()
            self.srv.server_close()
        finally:
            if self._prev_data is None:
                os.environ.pop("HARNESS_DATA", None)
            else:
                os.environ["HARNESS_DATA"] = self._prev_data
            if self._prev_home is None:
                os.environ.pop("HARNESS_HOME", None)
            else:
                os.environ["HARNESS_HOME"] = self._prev_home
            self._tmp.cleanup()

    def test_create_partner_materializes_identity_in_harness_home_and_all_endpoints_200(self) -> None:
        from harness_agent.memory import state

        self.assertEqual(self.srv.platform.partners.agents_dir().resolve(), (self.home_dir / "agents").resolve())
        self.assertEqual(state.agents_root().resolve(), (self.home_dir / "agents").resolve())

        persona_text = "温和细心、条理清晰的搭档，擅长整理笔记与日程。"
        code, created = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/partners",
            {
                "partner_id": "partner-xiaoman",
                "display_name": "小满",
                "persona_summary": persona_text,
            },
        )
        self.assertEqual(code, 201, created)

        # Must live under HARNESS_HOME/agents, NOT split-brained under HARNESS_DATA/agents.
        agent_dir = self.home_dir / "agents" / "partner-xiaoman"
        self.assertTrue((agent_dir / "identity.json").is_file())
        self.assertTrue((agent_dir / "IDENTITY.md").is_file())
        self.assertTrue((agent_dir / "SOUL.md").is_file())
        self.assertFalse((self.data_dir / "agents" / "partner-xiaoman").exists())

        ident = state.Identity("partner-xiaoman", create=False)
        self.assertEqual(ident.name, "小满")
        self.assertIn(persona_text, (agent_dir / "SOUL.md").read_text(encoding="utf-8"))

        # Every Workspace / Customize / Settings endpoint resolves the newly created partner with HTTP 200.
        for ep in (
            "/api/agent/chats?identity=partner-xiaoman&archived=0",
            "/api/app/persona?identity=partner-xiaoman",
            "/api/app/rules?identity=partner-xiaoman",
            "/api/app/about?identity=partner-xiaoman",
            "/api/partners/partner-xiaoman",
        ):
            st, payload = _http_json(self.base, self.tok, "GET", ep)
            self.assertEqual(st, 200, f"{ep} failed: {payload}")

        _, persona_payload = _http_json(self.base, self.tok, "GET", "/api/app/persona?identity=partner-xiaoman")
        files = {f["name"]: f["text"] for f in persona_payload.get("files", [])}
        self.assertIn("小满", files.get("IDENTITY.md", ""))
        self.assertIn(persona_text, files.get("SOUL.md", ""))

        _, about_payload = _http_json(self.base, self.tok, "GET", "/api/app/about?identity=partner-xiaoman")
        self.assertTrue(about_payload.get("fingerprint"), about_payload)
        self.assertIsInstance((about_payload.get("workspace") or {}).get("used_mb"), (int, float))
        self.assertIsInstance((about_payload.get("workspace") or {}).get("quota_mb"), int)

        # PATCH /api/partners syncs updated display_name & persona_summary back to disk.
        st_patch, patched = _http_json(
            self.base,
            self.tok,
            "PATCH",
            "/api/partners/partner-xiaoman",
            {"display_name": "小满Pro", "persona_summary": "升级版温柔整理达人"},
        )
        self.assertEqual(st_patch, 200, patched)
        self.assertEqual(state.display_name(agent_dir), "小满Pro")
        self.assertIn("升级版温柔整理达人", (agent_dir / "SOUL.md").read_text(encoding="utf-8"))

    def test_agent_created_identity_in_harness_home_syncs_to_app_platform_endpoints(self) -> None:
        from harness_agent.memory import state

        ident = state.Identity("default", create=True)
        ident.rename("林风")
        state.write_persona_md(ident.directory, "SOUL.md", "你是 林风，冷静细致的代码伙伴。")

        for ep in (
            "/api/partners/default",
            "/api/app/persona?identity=default",
            "/api/app/rules?identity=default",
            "/api/app/about?identity=default",
        ):
            st, payload = _http_json(self.base, self.tok, "GET", ep)
            self.assertEqual(st, 200, f"{ep} failed: {payload}")

        _, got = _http_json(self.base, self.tok, "GET", "/api/partners/default")
        self.assertEqual(got["partner"]["display_name"], "林风")
        self.assertIn("冷静细致的代码伙伴", got["partner"]["persona_summary"])

    def test_identity_settings_writes_to_harness_home_and_agent_runtime_reads_it(self) -> None:
        from harness.settings import IdentitySettings
        from harness_agent.memory import state

        code, created = _http_json(
            self.base,
            self.tok,
            "POST",
            "/api/partners",
            {"partner_id": "partner-kairo", "display_name": "陆明川"},
        )
        self.assertEqual(code, 201, created)

        model_id = "a" * 64
        st, patched = _http_json(
            self.base,
            self.tok,
            "PATCH",
            "/api/settings/identity/partner-kairo",
            {"agent.model": model_id},
        )
        self.assertEqual(st, 200, patched)
        self.assertEqual(patched["values"]["agent.model"], model_id)
        self.assertEqual(patched["own"]["agent.model"], model_id)

        canonical_file = self.home_dir / "agents" / "partner-kairo" / "settings.toml"
        legacy_file = self.data_dir / "agents" / "partner-kairo" / "settings.toml"
        self.assertTrue(canonical_file.is_file())
        self.assertFalse(legacy_file.exists())

        ident = state.Identity("partner-kairo", create=False)
        self.assertEqual(ident.effective().get("agent.model"), model_id)

        direct = IdentitySettings(self.data_dir, "partner-kairo")
        self.assertEqual(direct.file.resolve(), canonical_file.resolve())
        self.assertEqual(direct.get()["values"]["agent.model"], model_id)

    def test_identity_settings_falls_back_to_legacy_data_dir_and_migrates_on_write(self) -> None:
        legacy_dir = self.data_dir / "agents" / "partner-legacy"
        legacy_dir.mkdir(parents=True, exist_ok=True)
        model_id = "b" * 64
        (legacy_dir / "settings.toml").write_text(f'[agent]\nmodel = "{model_id}"\n', encoding="utf-8")

        st, got = _http_json(self.base, self.tok, "GET", "/api/settings/identity/partner-legacy")
        self.assertEqual(st, 200, got)
        self.assertEqual(got["values"]["agent.model"], model_id)
        self.assertEqual(got["own"]["agent.model"], model_id)

        st2, patched = _http_json(
            self.base,
            self.tok,
            "PATCH",
            "/api/settings/identity/partner-legacy",
            {"agent.reasoning_effort": "medium"},
        )
        self.assertEqual(st2, 200, patched)
        self.assertEqual(patched["own"]["agent.model"], model_id)
        self.assertEqual(patched["own"]["agent.reasoning_effort"], "medium")
        self.assertTrue((self.home_dir / "agents" / "partner-legacy" / "settings.toml").is_file())

    def test_explicit_isolated_root_does_not_leak_into_harness_home(self) -> None:
        from harness.settings import IdentitySettings

        with tempfile.TemporaryDirectory(prefix="isolated_root_") as iso_tmp:
            iso_root = Path(iso_tmp).resolve()
            iso_host = TaskHost(iso_root)
            iso_srv = HostServer(("127.0.0.1", 0), iso_host)
            try:
                self.assertEqual(iso_srv.platform.partners.agents_dir().resolve(), (iso_root / "agents").resolve())
                iso_settings = IdentitySettings(iso_root, "partner-iso")
                self.assertEqual(iso_settings.agents_root.resolve(), (iso_root / "agents").resolve())
            finally:
                iso_srv.server_close()


if __name__ == "__main__":
    unittest.main()
