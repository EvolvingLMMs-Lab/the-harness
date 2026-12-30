"""Keep the English and Chinese examples in sync with the commands and SDK."""

from pathlib import Path
import re
import unittest
from unittest.mock import patch

DOCS = Path(__file__).resolve().parents[1] / "docs/src/content/docs"


class DocsExamples(unittest.TestCase):
    def test_identity_examples_run_together(self):
        for docs in (DOCS, DOCS / "zh-cn"):
            text = (docs / "use/identities.md").read_text(encoding="utf-8")
            with patch("harness.sdk.Agent", autospec=True) as agent, patch("builtins.print"):
                work = agent.new.return_value = agent.return_value
                work.say.side_effect = [{"answer": "hello"}, {"queued": "m1", "chat": "trip"}]
                work.queue.return_value = {"queued": [{"id": "m1"}]}
                exec("\n".join(re.findall(r"```python\n(.*?)```", text, re.S)), {})
            work.queue_edit.assert_called_once_with("m1", "and then the videos", chat="trip")
            work.queue_remove.assert_called_once_with("m1", chat="trip")
            work.send_now.assert_not_called()
            entry = work.calendar_add.return_value["result"]["id"]
            work.calendar_restore.assert_called_once_with(entry)
            work.channels.assert_called_once()

    def test_limits_per_turn(self):
        for docs, scope in ((DOCS, "a turn"), (DOCS / "zh-cn", "每轮")):
            lines = (docs / "reference/settings.md").read_text(encoding="utf-8").splitlines()
            for key in ("max_steps", "max_minutes"):
                self.assertTrue(any(f"`limits.{key}`" in line and scope in line for line in lines), key)
