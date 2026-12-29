"""What a resident agent reads while it idles: today's spending is parsed again only when it
changed, and the memory's revision is read without its entries."""

import json
import os
import tempfile
import time
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
import harness  # noqa: F401  (a checkout's packages on the import path)


class Home(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        from harness_agent.memory.state import Identity

        self.identity = Identity("default")

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()


class Spending(Home):
    def test_todays_spending_is_parsed_again_only_when_it_changed(self):
        from harness import spending

        account = self.identity.account()
        path = account.directory / f"{spending.today()}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"cost_usd": 0.5, "priced": True}) + "\n")
        self.assertEqual(account.day()["cost_usd"], 0.5)
        real, parsed = type(path).read_text, []

        def reading(self_path, *args, **kwargs):
            if self_path == path:
                parsed.append(self_path)
            return real(self_path, *args, **kwargs)

        with mock.patch.object(type(path), "read_text", reading):
            self.assertEqual(account.day()["cost_usd"], 0.5)
            account.calls()[0]["cost_usd"] = 99          # a caller's copy, not the cache
            self.assertEqual(account.day()["cost_usd"], 0.5)
        self.assertEqual(parsed, [], "the unchanged file was not parsed again")
        time.sleep(0.01)
        with path.open("a") as stream:
            stream.write(json.dumps({"cost_usd": 0.25, "priced": True}) + "\n")
        self.assertEqual(account.day()["cost_usd"], 0.75)


class Memory(Home):
    def test_the_revision_is_read_without_the_entries(self):
        revision = self.identity.memory()["revision"]
        self.identity.remember("k", "a fact", source="test", expected=revision)
        with mock.patch.object(type(self.identity), "_all_entries", side_effect=AssertionError("every entry")):
            self.assertEqual(self.identity.memory_revision(), revision + 1)
