"""The session host's address file, read by every host lifecycle command."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import helpers
from harness.host import Host, address_file, read_address
from harness.paths import DATA_ENV


class AddressTests(unittest.TestCase):
    def test_a_file_that_is_not_an_address_reads_as_none(self):
        with tempfile.TemporaryDirectory() as directory:
            path = address_file(Path(directory))
            path.parent.mkdir(parents=True)
            for text in ("[1]", "null", '"http://127.0.0.1:1"', "7", "{"):
                path.write_text(text, encoding="utf-8")
                self.assertIsNone(read_address(Path(directory)), text)
                with mock.patch.dict(os.environ, {DATA_ENV: directory}):
                    self.assertIsNone(Host.connect(start=False), text)
            path.write_text('{"url": "u", "token": "t"}', encoding="utf-8")
            self.assertEqual(read_address(Path(directory)), {"url": "u", "token": "t"})


if __name__ == "__main__":
    unittest.main()
