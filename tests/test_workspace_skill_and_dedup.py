from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness.host.tasks import TaskHost
from harness.packages import addons


class TestWorkspaceSkillAndDedup(unittest.TestCase):
    def test_workspace_skill_passes_addon_validation_with_own_mixin_package(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        ws_skill_dir = repo_root / "packages" / "workspace" / "skills" / "workspace"
        info = addons.harness_skill(ws_skill_dir)
        self.assertEqual(info["name"], "workspace")
        self.assertEqual(info["embodiments"], ["workspace"])
        self.assertTrue((ws_skill_dir / "__init__.py").is_file())

    def test_task_host_skills_deduplicates_builtin_package_skills(self) -> None:
        fake_loaded = {
            "desktop": SimpleNamespace(summary="desktop summary"),
            "checklist": SimpleNamespace(summary="checklist summary"),
            "browser": SimpleNamespace(summary="browser summary"),
            "physical": SimpleNamespace(summary="physical summary"),
        }
        fake_addon_rows = [
            {"name": "desktop", "format": "harness", "summary": "desktop summary", "embodiments": ["desktop"], "package": "computer", "path": "/p/desktop"},
            {"name": "browser", "format": "harness", "summary": "browser summary", "embodiments": ["desktop"], "package": "browser", "path": "/p/browser"},
            {"name": "physical", "format": "harness", "summary": "physical summary", "embodiments": ["desktop"], "package": "computer", "path": "/p/physical"},
        ]
        host = SimpleNamespace(
            settings=SimpleNamespace(get=lambda: {}),
            workspaces=SimpleNamespace(provider=lambda _k: SimpleNamespace(builtin_skills=lambda _k: ("browser",))),
            packages=SimpleNamespace(),
            directory=Path("."),
            _package_context=lambda: ("desktop", "desktop"),
        )
        with (
            patch("harness.runtime.execution.skills.load_skills", return_value=fake_loaded),
            patch("harness.runtime.execution.skills.USER_PROBLEMS", {}),
            patch.object(addons, "skills", return_value=fake_addon_rows),
            patch.object(addons, "user_skills", return_value=[]),
        ):
            res = TaskHost.skills(host)
        names = [r["name"] for r in res["skills"]]
        self.assertEqual(names.count("desktop"), 1)
        self.assertEqual(names.count("browser"), 1)
        self.assertEqual(names.count("physical"), 1)
        self.assertEqual(names.count("checklist"), 1)


if __name__ == "__main__":
    unittest.main()
