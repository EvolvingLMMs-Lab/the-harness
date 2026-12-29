"""A conversation's lines show no dollars and the core's settings set no dollar limit: only
OpenRouter reports what a call cost, so a total read $0 on every other provider. Records keep
cost_usd. The one place with dollars is an agent identity's spending (spending.py), which
counts calls without a price apart instead of as $0."""
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import helpers  # noqa: F401  (source paths)
from harness import settings, transcript
from harness.host.sessions import spent
from test_tui_recovery import chat as bare_chat
from harness_agent.world.model import Model
from quota_helper import use

REPLY = {"event": "model_reply", "call": 0, "text": "Done.", "seconds": 2.0,
         "usage": {"input_tokens": 120, "output_tokens": 30, "cost_usd": 0.0342, "finish_reason": "stop"}}
REPORT = {"event": "agent_report", "agent": "a1", "status": "finished", "result": "ok",
          "model_calls": 3, "cost_usd": 0.25, "seconds": 4.0}


def texts(record):
    return [item["text"] for item in transcript.items(record, {}, timeline=True)]


class CostHiddenTests(unittest.TestCase):
    def test_timeline_lines_have_tokens_and_calls_but_no_dollars(self):
        reply, report = texts(REPLY), texts(REPORT)
        self.assertTrue(any("120 in / 30 out tokens" in text for text in reply))
        self.assertTrue(any("3 calls" in text for text in report))
        self.assertFalse(any("$" in text for text in reply + report), reply + report)

    def test_session_cell_counts_calls_only(self):
        self.assertEqual(spent({"model_calls": 3, "cost_usd": 0.5}), "3 calls")
        self.assertEqual(spent({"model_calls": 1, "cost_usd": 0.01}), "1 call")
        self.assertEqual(spent(None), "")

    def test_status_line_shows_no_spending(self):
        chat = self.chat()
        line = "".join(text for _, text in chat._status())
        self.assertIn("deepseek/deepseek-v4.1-flash", line)
        self.assertNotIn("$", line)

    def test_status_line_shows_the_identitys_spending_today(self):
        import tempfile
        from harness.spending import Account
        with tempfile.TemporaryDirectory() as folder:
            account = Account(folder)
            account.charge(SimpleNamespace(model="m"), {"cost_usd": 0.4567})
            account.charge(SimpleNamespace(model="local", base_url="http://127.0.0.1:8000/v1"), {})
            chat = self.chat()
            chat.identity = {"id": "work", "name": "工作", "account": folder}
            line = "".join(text for _, text in chat._status())
        self.assertIn("工作 (work) · today $0.46 · 1 unpriced calls", line)

    def test_the_usage_command_changes_the_quota_through_the_host(self):
        import asyncio
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            model, posted = Model(folder, clock=time.time), []

            def post(name, body):
                posted.append((name, body))
                return {"quota": model.change(**body)}

            chat, notes, tasks = self.chat(), [], []
            chat.identity = {"id": "work", "name": "work", "account": folder}
            chat.note = lambda text, style="dim": notes.append(text)
            chat.app.create_background_task = tasks.append
            chat._client = lambda: SimpleNamespace(identity="work", post=post)

            def usage(words):
                chat.do_usage(words)
                while tasks:
                    asyncio.run(tasks.pop())
                return notes[-1]

            self.assertEqual(usage("limit 3"), "24-hour limit $3 · Available now 100%")
            use(model, 0.5)
            self.assertEqual(usage("fill"), "24-hour limit $3 · Available now 100%")
            self.assertEqual(usage("limit none"), "24-hour limit No limit · Available now 100%")
            for wrong in ("limit 0.5", "limit 1001", "limit x", "limit nan"):
                self.assertIn("Enter 1–1000, or leave empty for no limit", usage(wrong))
            self.assertEqual(posted, [("usage", {"limit": 3.0}), ("usage", {"fill": True}), ("usage", {"limit": None})])
            chat.identity = None
            self.assertIn("per agent identity", usage(""))

    def chat(self):
        chat = bare_chat(status="IDLE", model="deepseek/deepseek-v4.1-flash")
        chat.app = SimpleNamespace(invalidate=Mock(),
                                   output=SimpleNamespace(get_size=lambda: SimpleNamespace(columns=160)))
        chat.show(REPLY)
        chat.show(REPORT)
        return chat

    def test_no_dollar_limit_setting(self):
        self.assertNotIn("max_cost_usd", settings.defaults()["limits"])
        with self.assertRaises(ValueError):
            settings.check("limits", "max_cost_usd", 1.0)


if __name__ == "__main__":
    unittest.main()
