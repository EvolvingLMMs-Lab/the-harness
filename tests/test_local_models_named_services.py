"""A service someone names is answered for by name: the-harness up."""
from __future__ import annotations

import sys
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
