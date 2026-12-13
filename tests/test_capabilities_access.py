"""Contract & regression tests for the Global Capability Catalog, per-bot access policy SSOT,
legacy skill-source migration, Share-to-Global promotion, L4 runtime enforcement, and HTTP routes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(_ROOT / "src"), str(_ROOT / "packages" / "agent"), str(_ROOT / "packages" / "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import access as core_access, settings as core_settings
from harness.host import connectors as connectors_mod
from harness.host.tasks import AttachPlace, TaskHost
from harness.packages import addons
from harness.sdk import access as sdk_access
from harness_agent import host as agent_host
from harness_agent.identity import commands as agent_commands
from harness_agent.memory import sources as skill_sources, state as agent_state
from harness_agent.memory.state import Identity
from harness_agent.runtime import session as agent_session
from harness_agent.runtime.life import Life
from harness_app import host as app_host


class _DummyChat:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class _MultiLifeServer:
    def __init__(self, lives: dict[str, Life], app_obj: TaskHost):
        self._lives = lives
        self.background = {"agent": self}
        self.app = app_obj

    def life(self, name: str) -> Life:
        if name in self._lives:
            return self._lives[name]
        raise KeyError(name)


def _write_skill(root: Path, name: str, body: str = "# Skill\n") -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {name} desc\n---\n{body}", encoding="utf-8")
    return d


class AccessPolicySSOTTests(unittest.TestCase):
    def test_sdk_reexports_access_ssot_and_normalizes_defaults(self):
        self.assertIs(sdk_access.normalize_access, core_access.normalize_access)
        self.assertIs(sdk_access.allows_item, core_access.allows_item)
        self.assertIs(sdk_access.allows_capability, core_access.allows_capability)

        pol = core_access.normalize_access(None)
        self.assertEqual(pol["mode"], "all")
        self.assertEqual(pol["mcp"], {"allow": [], "deny": []})
        self.assertEqual(pol["skills"], {"allow": [], "deny": []})
        for cap in core_access.CAPABILITIES:
            self.assertTrue(core_access.allows_capability(pol, cap))

        bad = core_access.normalize_access({
            "mode": "bogus",
            "mcp": {"allow": ["a", "a", ""], "deny": ["b"]},
            "capabilities": {"browser": False, "unknown_cap": False},
        })
        self.assertEqual(bad["mode"], "all")
        self.assertEqual(bad["mcp"], {"allow": ["a"], "deny": ["b"]})
        self.assertFalse(bad["capabilities"]["browser"])
        self.assertNotIn("unknown_cap", bad["capabilities"])

    def test_item_access_and_mode_transitions_preserve_effective_grants(self):
        pol = core_access.normalize_access(None)
        self.assertTrue(core_access.allows_item(pol, "mcp", "github"))

        # Blocklist mode (all)
        pol = core_access.set_item_access(pol, "mcp", "github", False)
        self.assertFalse(core_access.allows_item(pol, "mcp", "github"))
        self.assertTrue(core_access.allows_item(pol, "mcp", "linear"))

        # Switch all -> selected preserves currently granted items (linear, deploy) and excludes github
        pol = core_access.set_mode(
            pol,
            "selected",
            known_mcp=["github", "linear"],
            known_skills=["deploy", "audit"],
        )
        self.assertEqual(pol["mode"], "selected")
        self.assertFalse(core_access.allows_item(pol, "mcp", "github"))
        self.assertTrue(core_access.allows_item(pol, "mcp", "linear"))
        self.assertFalse(core_access.allows_item(pol, "mcp", "brand-new-server"))
        self.assertTrue(core_access.allows_item(pol, "skills", "deploy"))

        # Toggle in allowlist mode
        pol = core_access.set_item_access(pol, "mcp", "github", True)
        self.assertTrue(core_access.allows_item(pol, "mcp", "github"))
        pol = core_access.set_item_access(pol, "skills", "deploy", False)
        self.assertFalse(core_access.allows_item(pol, "skills", "deploy"))

        # Switch selected -> all preserves denied items in deny list
        pol = core_access.set_mode(
            pol,
            "all",
            known_mcp=["github", "linear"],
            known_skills=["deploy", "audit"],
        )
        self.assertEqual(pol["mode"], "all")
        self.assertTrue(core_access.allows_item(pol, "mcp", "github"))
        self.assertFalse(core_access.allows_item(pol, "skills", "deploy"))
        self.assertTrue(core_access.allows_item(pol, "skills", "brand-new-skill"))

        # Capabilities
        pol = core_access.set_capability(pol, "web_search", False)
        self.assertFalse(core_access.allows_capability(pol, "web_search"))
        with self.assertRaises(ValueError):
            core_access.set_capability(pol, "teleport", False)

    def test_settings_catalog_declares_14_pages_and_covers_all_core_settings(self):
        cat = core_settings.catalog()
        pages = cat["pages"]
        self.assertEqual(
            [p["id"] for p in pages if p["scope"] == "global"],
            ["general", "model", "safety", "rules", "skills", "mcp", "packages", "about"],
        )
        self.assertEqual(
            [p["id"] for p in pages if p["scope"] == "identity"],
            ["profile", "access", "learned", "channels", "budget", "usage"],
        )
        page_ids = {p["id"] for p in pages}
        for section, keys in core_settings.described().items():
            for key, item in keys.items():
                self.assertIn(item["page"], page_ids, f"{section}.{key} mapped to unknown page {item['page']}")
        self.assertEqual(core_settings.page_of("instructions", "load"), "rules")
        self.assertEqual(core_settings.page_of("packages", "auto_install"), "packages")


class GlobalSkillsMigrationAndL4EnforcementTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.home_dir = self.root / "home"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.data_dir)
        os.environ["HARNESS_HOME"] = str(self.home_dir)

    def tearDown(self):
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_legacy_identity_skill_sources_migrate_to_global_while_learned_skills_stay_private(self):
        ident = Identity("default")
        # Legacy installed skill + legacy skill-sources.json inside identity dir
        _write_skill(ident.directory / "skills", "imported_tool", "# Imported\n")
        (ident.directory / "skills" / "imported_tool" / "origin.json").write_text(
            json.dumps({"source": "installed", "from": "github:org/skills"}),
            encoding="utf-8",
        )
        (ident.directory / "skill-sources.json").write_text(
            json.dumps([{"id": "src-1", "kind": "git", "from": "github:org/skills", "skills": ["imported_tool"]}]),
            encoding="utf-8",
        )
        # Self-learned skill owned by default bot
        _write_skill(ident.directory / "skills", "my_reflex_skill", "# Learned\n")
        (ident.directory / "skills" / "my_reflex_skill" / "origin.json").write_text(
            json.dumps({"source": {"chat": "main"}, "evidence": "effective"}),
            encoding="utf-8",
        )

        # First migration moves installed source + installed skill into global data_dir
        res = skill_sources.migrate_legacy_identity_sources(self.data_dir)
        self.assertGreaterEqual(res["migrated_skills"], 1)
        self.assertGreaterEqual(res["migrated_sources"], 1)
        self.assertTrue((self.data_dir / "skills" / "imported_tool" / "SKILL.md").is_file())
        self.assertTrue((self.data_dir / "skill-sources.json").is_file())
        # Self-learned skill stays private inside the identity
        self.assertTrue((ident.directory / "skills" / "my_reflex_skill" / "SKILL.md").is_file())
        self.assertFalse((self.data_dir / "skills" / "my_reflex_skill").exists())

        # Second call is idempotent
        res2 = skill_sources.migrate_legacy_identity_sources(self.data_dir)
        self.assertEqual(res2["migrated_skills"], 0)

        # Share to Global copies learned skill into data_dir/skills with provenance and preserves bot's own copy
        promoted = skill_sources.promote_learned_skill(ident, "my_reflex_skill", data_dir=self.data_dir)
        self.assertEqual(promoted["name"], "my_reflex_skill")
        self.assertTrue((self.data_dir / "skills" / "my_reflex_skill" / "SKILL.md").is_file())
        self.assertTrue((ident.directory / "skills" / "my_reflex_skill" / "SKILL.md").is_file())
        origin = json.loads((self.data_dir / "skills" / "my_reflex_skill" / "origin.json").read_text(encoding="utf-8"))
        self.assertEqual(origin["from_identity"], "default")

        # Deleting the global copy removes only the global copy, leaving the bot's private copy untouched
        skill_sources.delete_global_skill("my_reflex_skill", data_dir=self.data_dir)
        self.assertFalse((self.data_dir / "skills" / "my_reflex_skill").exists())
        self.assertTrue((ident.directory / "skills" / "my_reflex_skill" / "SKILL.md").is_file())

    def test_l4_enforcement_filters_mcp_skills_search_browser_desktop_and_subagents(self):
        # Seed a global skill and two MCP servers
        _write_skill(self.data_dir / "skills", "global_deploy", "# Global deploy steps\n")
        _write_skill(self.data_dir / "skills", "global_secret", "# Secret ops\n")
        connectors_mod.mcp_add("linear", command="echo", args=["linear"], title="Linear", directory=self.data_dir)
        connectors_mod.mcp_add("private-db", command="echo", args=["db"], title="Private DB", directory=self.data_dir)

        # Configure two identities with distinct access policies
        bot_full = Identity("default")
        bot_limited = agent_state.create("public-helper", display="Public Helper", access_mode="selected")
        limited_pol = bot_limited.access_policy()
        limited_pol = core_access.set_item_access(limited_pol, "mcp", "linear", True)
        limited_pol = core_access.set_item_access(limited_pol, "skills", "global_deploy", True)
        limited_pol = core_access.set_capability(limited_pol, "web_search", False)
        limited_pol = core_access.set_capability(limited_pol, "browser", False)
        limited_pol = core_access.set_capability(limited_pol, "desktop", False)
        limited_pol = core_access.set_capability(limited_pol, "subagents", False)
        bot_limited.set_access_policy(limited_pol)

        # Give public-helper its own private learned skill
        _write_skill(bot_limited.directory / "skills", "helper_own", "# Helper private skill\n")

        # 1. Global skill discovery + TaskHost.skills_on filtering
        user_sk = addons.user_skills(self.data_dir)
        self.assertEqual({s["name"] for s in user_sk}, {"global_deploy", "global_secret"})

        app = TaskHost(directory=self.data_dir)
        app.settings.update({"session": {"agents": "on"}})
        full_skills_on = app.skills_on(access_policy=bot_full.access_policy())
        limited_skills_on = app.skills_on(access_policy=bot_limited.access_policy())
        self.assertIn("global_deploy", full_skills_on["agent"])
        self.assertIn("global_secret", full_skills_on["agent"])
        self.assertIn("global_deploy", limited_skills_on["agent"])
        self.assertNotIn("global_secret", limited_skills_on["agent"])
        self.assertIn("agents", full_skills_on["enable"])
        self.assertNotIn("agents", limited_skills_on["enable"])
        self.assertNotIn("browser", limited_skills_on["enable"])
        self.assertNotIn("screens", limited_skills_on["enable"])
        self.assertNotIn("windowtools", limited_skills_on["enable"])

        # 2. authorized_global_skill_dirs & _skill_commands
        auth_dirs = skill_sources.authorized_global_skill_dirs(bot_limited, data_dir=self.data_dir)
        self.assertEqual(list(auth_dirs.keys()), ["global_deploy"])

        cmds = [
            c["name"]
            for c in agent_commands._skill_commands(
                bot_limited,
                skills=[{"name": "helper_own", "description": "Helper private skill"}],
            )
        ]
        self.assertIn("global_deploy", cmds)
        self.assertIn("helper_own", cmds)
        self.assertNotIn("global_secret", cmds)

        # 3. TaskHost.config L4 enforcement for web_search & mcp filtering
        choice = {"provider": "openai", "model": "gpt-4o"}
        cfg_full = app.config(choice=choice, access_policy=bot_full.access_policy())
        cfg_limited = app.config(choice=choice, access_policy=bot_limited.access_policy())
        self.assertIsNotNone(cfg_full.runtime.get("search"))
        self.assertIsNone(cfg_limited.runtime.get("search"))
        self.assertEqual(set((cfg_full.runtime.get("mcp") or {}).keys()), {"linear", "private-db"})
        self.assertEqual(set((cfg_limited.runtime.get("mcp") or {}).keys()), {"linear"})

        # 4. AttachPlace L4 enforcement for browser & desktop capabilities
        attach = AttachPlace(app, None, "run-1")
        self.assertEqual(attach.level("browser", {"access": limited_pol}), ("never", False))
        self.assertEqual(attach.level("desktop", {"access": limited_pol}), ("never", False))
        self.assertNotEqual(attach.level("browser", {"access": bot_full.access_policy()})[0], "never")

        # 5. Live Life L4 checks: _has_identity_skills, _read_skill_action, _host_tools, context mcp filtering
        life_limited = Life(bot_limited, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life_limited.start()
        try:
            from types import SimpleNamespace

            self.assertTrue(agent_session.Session._has_identity_skills(life_limited))
            self.assertIn("Global deploy steps", life_limited._read_skill_action("main", {"name": "global_deploy"})["skill"])
            self.assertIn("Helper private skill", life_limited._read_skill_action("main", {"name": "helper_own"})["skill"])
            with self.assertRaises(Exception):
                life_limited._read_skill_action("main", {"name": "global_secret"})

            fake_sess = SimpleNamespace(
                identity=bot_limited,
                authority="own",
                _task_run=None,
                _life_tools=lambda: object(),
                _is_worker=lambda: False,
                _is_maintenance=lambda: False,
                _is_shared_room=lambda: False,
            )
            host_tools = agent_session.Session._host_tools(
                fake_sess,
                run=SimpleNamespace(browser_acquirer=lambda: object()),
            )
            self.assertNotIn("browser", host_tools)

            # Context MCP breakdown includes only authorized linear server, never denied private-db
            ctx_snap = life_limited.context("main")
            mcp_names = [m["name"] for m in ((ctx_snap.get("details") or {}).get("mcp_tools") or [])]
            self.assertIn("linear", mcp_names)
            self.assertNotIn("private-db", mcp_names)
        finally:
            life_limited.close()

    def test_access_and_app_api_routes_roundtrip_and_invalidate_sessions(self):
        _write_skill(self.data_dir / "skills", "global_deploy", "# Global deploy\n")
        connectors_mod.mcp_add("linear", command="echo", args=["linear"], title="Linear", directory=self.data_dir)
        connectors_mod.mcp_add("github", command="echo", args=["gh"], title="GitHub", directory=self.data_dir)
        bot_a = Identity("default")
        bot_b = agent_state.create("public-helper", display="Public Helper")
        _write_skill(bot_a.directory / "skills", "triage_bug", "# Triage\n")

        # Register a folder place so /api/app/rules exposes projects[]
        proj_dir = self.root / "my-proj"
        proj_dir.mkdir()
        (proj_dir / "AGENTS.md").write_text("# Proj rules\n", encoding="utf-8")
        bot_a.set_section("places", {"proj-1": {"kind": "folder", "folder": str(proj_dir), "title": "my-proj"}})

        life_a = Life(bot_a, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life_b = Life(bot_b, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life_a.start()
        life_b.start()
        try:
            app = TaskHost(directory=self.data_dir)
            srv = _MultiLifeServer({"default": life_a, "public-helper": life_b}, app)

            # GET /api/agent/access
            snap = agent_host.access(srv, {"identity": "default", "all_learned": "1"})
            self.assertEqual(snap["identity"], "default")
            self.assertEqual({i["id"] for i in snap["identities"]}, {"default", "public-helper"})
            self.assertEqual({s["name"] for s in snap["mcp_servers"]}, {"linear", "github"})
            self.assertTrue(any(s["name"] == "global_deploy" for s in snap["global_skills"]))
            self.assertTrue(any(s["name"] == "triage_bug" and s["identity"] == "default" for s in snap["all_learned_skills"]))

            # POST /api/agent/access -> set_item_bots grants github ONLY to default
            agent_host.access(srv, {"action": "set_item_bots", "domain": "mcp", "name": "github", "bots": ["default"]})
            self.assertTrue(core_access.allows_item(bot_a.access_policy(), "mcp", "github"))
            self.assertFalse(core_access.allows_item(bot_b.access_policy(), "mcp", "github"))

            # POST /api/agent/access -> set_mode & set_capability on public-helper
            agent_host.access(srv, {"identity": "public-helper", "action": "set_mode", "mode": "selected"})
            self.assertEqual(bot_b.access_policy()["mode"], "selected")
            self.assertTrue(core_access.allows_item(bot_b.access_policy(), "mcp", "linear"))
            self.assertFalse(core_access.allows_item(bot_b.access_policy(), "mcp", "github"))

            agent_host.access(srv, {"identity": "public-helper", "action": "set_capability", "capability": "desktop", "allowed": False})
            self.assertFalse(core_access.allows_capability(bot_b.access_policy(), "desktop"))

            # POST /api/agent/access -> promote_skill shares triage_bug to global
            prom = agent_host.access(srv, {"identity": "default", "action": "promote_skill", "name": "triage_bug"})
            self.assertEqual(prom["result"]["name"], "triage_bug")
            self.assertTrue((self.data_dir / "skills" / "triage_bug" / "SKILL.md").is_file())

            # POST /api/agent/settings with access.* keys (TUI parity path)
            agent_host.settings(srv, {"identity": "public-helper", "key": "access.mcp.github", "value": True})
            self.assertTrue(core_access.allows_item(bot_b.access_policy(), "mcp", "github"))
            agent_host.settings(srv, {"identity": "public-helper", "key": "access.capability.web_search", "value": False})
            self.assertFalse(core_access.allows_capability(bot_b.access_policy(), "web_search"))

            # /api/app/skill?scope=global reads global skill files
            sk_res = app_host.skill(srv, {"scope": "global", "name": "triage_bug"})
            self.assertTrue(any(f["name"] == "SKILL.md" and "# Triage" in f["text"] for f in sk_res["files"]))

            # /api/app/rules exposes all registered projects and saves to a specific place
            from types import SimpleNamespace
            life_a.places["proj-1"] = SimpleNamespace(
                kind="folder",
                row={"id": "proj-1", "kind": "folder", "folder": str(proj_dir), "title": "my-proj"},
            )
            rules_res = app_host.rules(srv, {"identity": "default"})
            self.assertTrue(any(p["place"] == "proj-1" for p in rules_res.get("projects") or []))
            app_host.rules(srv, {
                "identity": "default",
                "scope": "project",
                "place": "proj-1",
                "file": "AGENTS.md",
                "text": "# Updated project rule\n",
            })
            self.assertEqual((proj_dir / "AGENTS.md").read_text(encoding="utf-8"), "# Updated project rule\n")
        finally:
            life_a.close()
            life_b.close()

    def test_global_executable_skill_adopted_and_l4_gated_per_bot(self):
        from harness_agent.identity import take as agent_take

        src_dir = self.root / "src_global_calc"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "SKILL.md").write_text(
            "---\nname: global_calc\ndescription: Add two numbers\n---\n# Global Calc\n",
            encoding="utf-8",
        )
        (src_dir / "program.py").write_text(
            "def main(a=1, b=2):\n    return {'sum': a + b}\n",
            encoding="utf-8",
        )
        (src_dir / "test.py").write_text(
            "assert main(2, 3) == {'sum': 5}\n",
            encoding="utf-8",
        )

        bot_allowed = Identity("default")
        bot_denied = agent_state.create("restricted-bot", display="Restricted", access_mode="selected")

        life_allowed = Life(bot_allowed, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life_denied = Life(bot_denied, model=lambda *a, **k: _DummyChat(), orient_on_start=False)
        life_allowed.start()
        life_denied.start()
        try:
            added = skill_sources.add(life_allowed, str(src_dir))
            self.assertEqual(added["added"], ["global_calc"])
            g_dir = skill_sources.global_skills_root() / "global_calc"
            self.assertTrue((g_dir / "program.proposed.py").is_file())

            # Denied bot cannot adopt/promote the global skill
            self.assertEqual(agent_take.test_adopted(bot_denied, names=["global_calc"]), [])

            # Authorized bot tests and promotes program.proposed.py -> program.py
            adopted = agent_take.test_adopted(bot_allowed, names=["global_calc"])
            self.assertEqual(len(adopted), 1)
            self.assertTrue(adopted[0]["ok"], adopted)
            self.assertTrue((g_dir / "program.py").is_file())

            # Authorized bot executes global skill; denied bot is refused at L4
            ok_out = life_allowed.run_skill("main", "global_calc", {"a": 4, "b": 6}, {}, {"manual": True})
            self.assertEqual(ok_out.get("end"), "done", ok_out)
            self.assertEqual(json.loads(ok_out["result"]), {"sum": 10})

            denied_out = life_denied.run_skill("main", "global_calc", {"a": 4, "b": 6}, {}, {"manual": True})
            self.assertEqual(denied_out.get("end"), "refused", denied_out)
        finally:
            life_allowed.close()
            life_denied.close()


if __name__ == "__main__":
    unittest.main()
