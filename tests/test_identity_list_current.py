"""The identity list marks the one used when none is named: the only one, before `agent use`
was ever run (the list's "● current" legend matched no row)."""

import os
import tempfile
import unittest
from unittest import mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)


class CurrentTests(unittest.TestCase):
    def test_the_only_identity_is_current(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": folder, "HARNESS_DATA": folder}):
            from harness_agent.sdk import Agent
            from harness_agent.memory.state import Identity

            Identity("default")
            self.assertEqual([(row["id"], row["current"]) for row in Agent.list()], [("default", True)])
            Identity("second")
            self.assertEqual(sorted((row["id"], row["current"]) for row in Agent.list()),
                             [("default", False), ("second", False)], "two and none chosen: none is")


if __name__ == "__main__":
    unittest.main()
