"""A service someone names is answered for by name: the-harness up, doctor and fetch."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers

sys.path.insert(0, str(helpers.ROOT / "packages" / "local-models"))

SERVICE = "qwen3-vl-32b"


def placed(**modes):
    """A deploy that places services by `modes`; any other service is off."""
    return SimpleNamespace(
        name="mine", placements={name: SimpleNamespace(mode=mode) for name, mode in modes.items()},
        placement=lambda name: SimpleNamespace(mode=modes.get(name, "off")))


class UpTests(TestCase):
    def up(self, deploy, names):
        from harness_local_models import supervisor

        self.log = []
        with mock.patch.object(supervisor, "_spawn", return_value=None) as self.spawn, \
                mock.patch.object(supervisor, "start_broker"), \
                mock.patch.object(supervisor, "status", side_effect=lambda deploy, names=None: list(names or ["ALL"])):
            return supervisor.up(deploy, names, log=self.log.append)

    def test_a_named_service_that_is_off_is_an_error_not_every_other_service(self):
        with self.assertRaisesRegex(ValueError, f"{SERVICE} is off in deploy mine"):
            self.up(placed(units="resident"), [SERVICE])
        self.spawn.assert_not_called()

    def test_a_named_on_demand_service_is_shown_and_not_started(self):
        rows = self.up(placed(units="resident", policy="on_demand"), ["policy"])
        self.assertEqual(rows, ["policy"])
        self.spawn.assert_not_called()
        self.assertIn("policy: on_demand in deploy mine; not started by the-harness up", self.log)

    def test_named_and_unnamed_resident_services_start_as_before(self):
        self.assertEqual(self.up(placed(units="resident", other="resident"), ["units"]), ["units"])
        self.assertEqual([call.args[1] for call in self.spawn.call_args_list], ["units"])
        self.assertEqual(self.up(placed(units="resident", policy="on_demand"), None), ["units"])


class DoctorAndFetchTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patch = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.folder / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("HARNESS_DEPLOY", None)

    def doctor(self, deploy, names):
        from harness_local_models import provision, tools

        row = lambda deploy, name: {"name": name, "what": "service", "installed": False}  # noqa: E731
        with mock.patch.object(tools, "gpus", return_value=None), \
                mock.patch.object(provision, "service_status", side_effect=row):
            return tools.doctor(deploy, names=names)

    def test_doctor_of_a_named_service_this_machine_cannot_place_is_not_ready(self):
        from harness_local_models.deploy import load_deploy

        report = self.doctor(load_deploy(None), [SERVICE])
        self.assertFalse(report["ok"])
        self.assertEqual([row["name"] for row in report["installed"]], [SERVICE])
        self.assertEqual(report["installed"][0]["installed"], "no")
        self.assertEqual(report["to_install"], [])
        self.assertRegex(report["problems"][0], f"^{SERVICE}: off here: no GPU of this machine has .* GB free")

    def test_doctor_of_a_service_a_deploy_file_turns_off_says_so(self):
        from harness_local_models.deploy import load_deploy

        path = self.folder / "mine.toml"
        path.write_text(f'[services.{SERVICE}]\nmode = "off"\n', encoding="utf-8")
        report = self.doctor(load_deploy(path), [SERVICE])
        self.assertFalse(report["ok"])
        self.assertRegex(report["problems"][0], f"^{SERVICE}: off in deploy mine: ")

    def test_doctor_without_names_still_leaves_services_that_are_off_alone(self):
        from harness_local_models.deploy import load_deploy

        path = self.folder / "mine.toml"
        path.write_text(f'[services.{SERVICE}]\nmode = "off"\n', encoding="utf-8")
        report = self.doctor(load_deploy(path), None)
        self.assertTrue(report["ok"])
        self.assertEqual(report["installed"], [])

    def test_fetch_of_an_unknown_service_names_the_services(self):
        from harness_local_models import tools
        from harness_local_models.deploy import load_deploy

        with self.assertRaisesRegex(ValueError, "Unknown service 'nope'; known: "):
            tools.fetch(load_deploy(None), "nope")
