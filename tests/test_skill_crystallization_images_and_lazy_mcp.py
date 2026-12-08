"""Tests for PR E1 (Module 5):
1. A_tree executable skill crystallization (`script_path`/`test_path` + `bt_mount_suggestion`),
   place-specific behavior reminders, multi-step `Sequence`/`Selector` skill subtree execution,
   and 3-run `< 0.25` auto-disable fallback.
2. Safe in-chat image artifacts (`.png`/`.jpg`/`.webp`/`.svg` with magic-byte + SVG script
   validation, L4 SpaceTable containment, `/api/app/artifact?raw=1` strict CSP + nosniff).
3. On-demand heavy external MCP connector loading (`on_demand=true` excluded from eager startup,
   activatable via `active_on_demand`, `authorize_connector`, and `ConnectorBridgeServer.add_server`).
"""

import base64
import os
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (registers workspace package source paths)
from harness_agent.runtime.life import Life
from harness_agent.memory.state import Identity
from harness_app import host as app_host
from harness_external_agents.tool_bridge import ConnectorBridgeServer

from harness.core.artifacts import (
    is_image_artifact_mime,
    normalize_chat_artifact_name,
    validate_image_artifact_bytes,
)
from harness.host import connectors as host_connectors
from harness.host.tasks import TaskHost
from harness.services.connectors import authorize_connector, configured_servers
from harness.settings import Credentials, Settings


# Minimal valid 1x1 transparent PNG
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)

_SAFE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="32" viewBox="0 0 64 32">'
    '<rect width="64" height="32" rx="6" fill="#2563eb"/>'
    '<text x="32" y="21" text-anchor="middle" fill="#ffffff" font-size="12">OK</text>'
    "</svg>"
)


class _DummyServer:
    def __init__(self, identity_id: str, folder: Path, life: Life):
        self._row = {"id": identity_id, "folder": str(folder)}
        self._life = life

    def identities(self):
        return [self._row]


class SkillCrystallizationAndBTSubtreeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self.project = self.root / "proj"
        self.project.mkdir()
        self.outside = self.root / "outside_secret"
        self.outside.mkdir()
        self.identity = Identity("neon")
        self.life = Life(self.identity, orient_on_start=False)
        row = self.life.connect("folder", folder=str(self.project), title="Project", proactive="do")
        self.place_id = row["id"]
        self.chat = f"place-{self.place_id}"
        self.life.chats.ensure(self.chat, kind="place", title="Project", place=self.place_id)

    def tearDown(self):
        self.life.close()
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_crystallize_skill_from_script_path_and_bt_mount_suggestion(self):
        script = self.project / "scripts" / "check_num.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(
            "def main(event=None, value=0, **kwargs):\n"
            "    return {'doubled': int(value) * 2}\n",
            encoding="utf-8",
        )
        test_file = self.project / "scripts" / "test_check_num.py"
        test_file.write_text(
            "assert main(value=21) == {'doubled': 42}\n",
            encoding="utf-8",
        )

        res = self.life._learn_skill_action(
            self.chat,
            {
                "name": "double_value",
                "description": "Double an integer value deterministically.",
                "script_path": "scripts/check_num.py",
                "test_path": "scripts/test_check_num.py",
            },
        )
        self.assertEqual(res.get("learned"), "double_value")
        self.assertEqual(res.get("kind"), "program")
        self.assertEqual(res.get("script_path"), str(script.resolve()))
        sugg = res.get("bt_mount_suggestion")
        self.assertIsInstance(sugg, dict)
        self.assertEqual(sugg.get("op"), "add")
        self.assertEqual(sugg.get("do"), {"skill": "double_value"})
        # Mounting the returned suggestion directly into the Behavior Tree succeeds.
        mounted = self.life.tree.evolve(authority="own", **{**sugg, "when": {"event": "custom.double"}})
        self.assertEqual(mounted["name"], "auto_double_value")

        # L4 boundary: unconnected folder outside project/workspace must be refused.
        evil = self.outside / "evil.py"
        evil.write_text("def main(event=None, **kw): return {}\n", encoding="utf-8")
        evil_test = self.outside / "test_evil.py"
        evil_test.write_text("assert main() == {}\n", encoding="utf-8")
        blocked = self.life._learn_skill_action(
            self.chat,
            {
                "name": "evil_skill",
                "description": "Should be blocked",
                "script_path": str(evil),
                "test_path": str(evil_test),
            },
        )
        self.assertEqual(blocked.get("propose"), "nothing")
        self.assertIn("outside readable spaces", blocked.get("why", ""))

    def test_place_specific_behavior_hint_in_notes(self):
        self.life.learning.learn_skill(
            self.chat,
            {"name": "ship_pr", "description": "Create and merge a PR cleanly."},
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="ship_pr_proj_ctx",
            kind="leaf",
            parent="root",
            when={"all": [{"action": "ship_pr"}, {"fact": "chat_place", "is": self.place_id}]},
            do={"inject": {"text": "Always use worktrees in proj."}},
            about="proj ship_pr context",
        )
        notes = self.life.learning.notes(self.chat, native_agent=True)
        self.assertIn(f"Active place-specific behaviors for {self.place_id}: ship_pr", notes)

    def test_sequence_and_selector_skill_subtrees_with_auto_demote(self):
        calls: list[str] = []
        fail_primary = {"flag": False}

        def fake_skill_runner(chat, skill_name, args, event, taken):
            calls.append(skill_name)
            if skill_name == "step_one" and fail_primary["flag"]:
                return {"end": "failed", "reason": "primary step failed"}
            if skill_name == "flaky_skill":
                return {"end": "failed", "reason": "always fails"}
            return {"end": "done", "result": f"ran:{skill_name}"}

        self.life.hooks["skill"] = fake_skill_runner

        # 1. Sequence [step_one, step_two] under awake_own runs both on success, halts step_two on failure.
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="seq_pipeline",
            kind="sequence",
            parent="awake_own",
            before="paced_own",
            when={"event": "custom.seq"},
            about="two-step skill pipeline",
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="seq_step_1",
            kind="leaf",
            parent="seq_pipeline",
            when={"event": "custom.seq"},
            do={"skill": "step_one"},
            about="step 1",
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="seq_step_2",
            kind="leaf",
            parent="seq_pipeline",
            when={"event": "custom.seq"},
            do={"skill": "step_two"},
            about="step 2",
        )

        ev = {"kind": "custom.seq", "scope": "world", "place": self.place_id, "time": 100.0, "seq": 1}
        self.life._route(self.chat, ev)
        self.assertEqual(calls, ["step_one", "step_two"])

        calls.clear()
        fail_primary["flag"] = True
        self.life._route(self.chat, {**ev, "seq": 2})
        self.assertEqual(calls, ["step_one"])

        # 2. Selector [flaky_leaf, backup_leaf]: falls back immediately AND auto-disables flaky_leaf after 3 runs.
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="sel_chain",
            kind="selector",
            parent="awake_own",
            before="paced_own",
            when={"event": "custom.sel"},
            about="selector fallback chain",
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="sel_flaky",
            kind="leaf",
            parent="sel_chain",
            when={"event": "custom.sel"},
            do={"skill": "flaky_skill"},
            about="flaky primary",
        )
        self.life.tree.evolve(
            authority="own",
            op="add",
            name="sel_backup",
            kind="leaf",
            parent="sel_chain",
            when={"event": "custom.sel"},
            do={"skill": "backup_skill"},
            about="reliable backup",
        )

        sel_ev = {"kind": "custom.sel", "scope": "world", "place": self.place_id, "time": 200.0}
        for i in range(3):
            calls.clear()
            self.life._route(self.chat, {**sel_ev, "seq": 10 + i})
            self.assertEqual(calls, ["flaky_skill", "backup_skill"])

        # After 3 failures (0/3 < 0.25), sel_flaky is automatically disabled; 4th event goes straight to backup!
        self.assertFalse(self.life.tree.node("sel_flaky")["enabled"])
        calls.clear()
        self.life._route(self.chat, {**sel_ev, "seq": 20})
        self.assertEqual(calls, ["backup_skill"])


class SafeImageArtifactsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self.project = self.root / "proj"
        self.project.mkdir()
        self.outside = self.root / "outside"
        self.outside.mkdir()
        self.identity = Identity("neon")
        self.life = Life(self.identity, orient_on_start=False)
        row = self.life.connect("folder", folder=str(self.project), title="Project", proactive="do")
        self.place_id = row["id"]
        self.chat = f"place-{self.place_id}"
        self.life.chats.ensure(self.chat, kind="place", title="Project", place=self.place_id)

    def tearDown(self):
        self.life.close()
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_image_validation_and_publish_png_and_svg(self):
        self.assertTrue(is_image_artifact_mime("image/png"))
        self.assertEqual(normalize_chat_artifact_name("chart.png"), ("chart.png", "image/png"))
        with self.assertRaises(ValueError):
            validate_image_artifact_bytes(b"not a png", "image/png")
        with self.assertRaises(ValueError):
            validate_image_artifact_bytes(b"<svg><script>alert(1)</script></svg>", "image/svg+xml")
        with self.assertRaises(ValueError):
            validate_image_artifact_bytes(b'<svg onload="alert(1)"></svg>', "image/svg+xml")

        # Publish PNG from workspace path
        png_src = self.project / "plots" / "loss.png"
        png_src.parent.mkdir(parents=True, exist_ok=True)
        png_src.write_bytes(_PNG_1X1)
        res = self.life.write_artifact(self.chat, {"path": "plots/loss.png", "title": "Loss curve"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["mime"], "image/png")
        self.assertEqual(res["display"], "inline")
        self.assertTrue(Path(res["path"]).is_file())
        self.assertEqual(Path(res["path"]).read_bytes(), _PNG_1X1)

        # Publish static SVG from inline content
        svg_res = self.life.write_artifact(self.chat, {"name": "badge.svg", "content": _SAFE_SVG})
        self.assertTrue(svg_res["ok"])
        self.assertEqual(svg_res["mime"], "image/svg+xml")
        self.assertEqual(svg_res["display"], "inline")

        # L4 boundary: unconnected outside PNG must be refused
        outside_png = self.outside / "leak.png"
        outside_png.write_bytes(_PNG_1X1)
        with self.assertRaises(ValueError):
            self.life.write_artifact(self.chat, {"path": str(outside_png)})

        # Host HTTP handler serves raw bytes with nosniff + strict CSP, and clean JSON metadata without raw=1
        srv = _DummyServer(self.identity.id, self.identity.root, self.life)
        raw_resp = app_host.artifact(srv, {"identity": self.identity.id, "chat": self.chat, "name": "loss.png", "raw": "1"})
        self.assertIsInstance(raw_resp, tuple)
        raw_bytes, content_type, headers = raw_resp
        self.assertEqual(raw_bytes, _PNG_1X1)
        self.assertEqual(content_type, "image/png")
        hdr_map = dict(headers)
        self.assertEqual(hdr_map.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src 'none'", hdr_map.get("Content-Security-Policy", ""))

        meta_resp = app_host.artifact(srv, {"identity": self.identity.id, "chat": self.chat, "name": "loss.png"})
        self.assertTrue(meta_resp["is_image"])
        self.assertEqual(meta_resp["text"], "")
        self.assertIn("raw=1", meta_resp["url"])


class OnDemandMcpLoadingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_on_demand_mcp_excluded_from_eager_and_activatable(self):
        eager_row = host_connectors.mcp_add(
            "light-srv", command="python", args=["-V"], directory=self.dir
        )
        lazy_row = host_connectors.mcp_add(
            "chrome-devtools", command="npx", args=["-y", "chrome-devtools-mcp@latest"],
            on_demand=True, directory=self.dir,
        )
        self.assertFalse(eager_row["on_demand"])
        self.assertTrue(lazy_row["on_demand"])

        settings = Settings(self.dir).get()
        creds = Credentials(self.dir)
        eager = configured_servers(settings, creds)
        self.assertIn("light-srv", eager)
        self.assertNotIn("chrome-devtools", eager)

        activated = configured_servers(settings, creds, active_on_demand=["chrome-devtools"])
        self.assertIn("chrome-devtools", activated)
        self.assertTrue(activated["chrome-devtools"]["on_demand"])

        # Live authorization still allows an activated on_demand server.
        authorize_connector(settings, creds, activated["chrome-devtools"])

        # TaskHost reflects eager vs on_demand catalog cleanly.
        host = TaskHost(self.dir)
        try:
            self.assertIn("light-srv", host.mcp_servers())
            self.assertNotIn("chrome-devtools", host.mcp_servers())
            self.assertIn("chrome-devtools", host.mcp_servers(active_on_demand=["chrome-devtools"]))
            od = host.on_demand_mcp_servers()
            self.assertEqual([r["id"] for r in od], ["chrome-devtools"])
        finally:
            host.close()

        # Toggling on_demand off restores eager loading.
        toggled = host_connectors.mcp_on_demand("chrome-devtools", False, directory=self.dir)
        self.assertFalse(toggled["on_demand"])
        self.assertIn("chrome-devtools", configured_servers(Settings(self.dir).get(), creds))

    def test_connector_bridge_dynamic_add_server(self):
        bridge = ConnectorBridgeServer({"light": {"command": "echo", "args": ["ok"]}})
        try:
            self.assertEqual([s["name"] for s in bridge.mcp_server_specs()], ["light"])
            added = bridge.add_server("chrome-devtools", {"command": "echo", "args": ["lazy"]})
            self.assertTrue(added)
            self.assertEqual(
                [s["name"] for s in bridge.mcp_server_specs()],
                ["chrome-devtools", "light"],
            )
        finally:
            bridge.close()


if __name__ == "__main__":
    unittest.main()
