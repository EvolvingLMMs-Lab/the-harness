"""The model function of the new core, with a small program in the place of the Claude command line."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from harness_agent.runtime.core_model import ClaudeCommand, ModelCallError
from harness_agent.runtime.model_front import DeclaredAction, Identity, Shown, build_model_input, read_answer

MODEL = "claude-opus-5-6"
# Says back what it was given, the way the command prints a result; `{change}` makes it say something else.
PROGRAM = """
import json, os, sys, time
argv = sys.argv[1:]
given = {{"argv": argv, "stdin": sys.stdin.buffer.read().decode("utf-8"), "cwd": os.getcwd(), "files": os.listdir("."),
         "system": open(argv[argv.index("--system-prompt-file") + 1], encoding="utf-8").read(),
         "env": [k for k in os.environ if k.startswith(("CLAUDE", "ANTHROPIC"))]}}
out = {{"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(given), "total_cost_usd": 0.02,
       "usage": {{"input_tokens": 2, "output_tokens": 5}}, "modelUsage": {{"claude-opus-5-6": {{"canonicalModel": "claude-opus-5-6"}}}}}}
code = 0
{change}
sys.stdout.buffer.write(json.dumps(out).encode("utf-8"))
sys.exit(code)
"""


class ClaudeCommandTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.after = []

    def model(self, change="", **options):
        program = self.folder / "program.py"
        program.write_text(PROGRAM.format(change=textwrap.dedent(change)), encoding="utf-8")
        given = {"before": lambda: None, "after": lambda reported, seconds, error: self.after.append((reported, error)), **options}
        return ClaudeCommand(self.folder / "model", agent_id="ada", model=MODEL, command=[sys.executable, str(program)], **given)

    def log(self):
        return [json.loads(line) for line in (self.folder / "model" / "calls.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_the_body_goes_in_on_standard_input_and_the_answer_comes_back_as_it_is(self):
        body = "一段很长的描述\n" * 20000  # longer than any Windows command line
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "x", "ANTHROPIC_API_KEY": "k"}):
            given = json.loads(self.model()("系统说的话", body, '[{"action": "看"}]'))
        self.assertEqual(given["stdin"], body + '\n\n[{"action": "看"}]')
        self.assertEqual((given["system"], given["files"], given["env"]), ("系统说的话", [], []))
        self.assertNotIn("描述", " ".join(given["argv"]))
        self.assertEqual(given["argv"][given["argv"].index("--model") + 1], MODEL)
        self.assertEqual(given["argv"][given["argv"].index("--tools") + 1], "")

    def test_a_model_input_goes_through_unchanged_and_the_answer_is_read_against_it(self):
        put = DeclaredAction("架子", "put_note", "Leaves a note.", {
            "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
        given = build_model_input(Identity("ada", "Ada", "我叫 Ada。"), Shown("架子", {"格子": ["一"]}, ("*",)), actions=[put])
        answer = json.dumps([{"object": "架子", "action": "put_note", "arguments": {"text": "在"}, "references": []}])
        got = self.folder / "got.json"
        model = self.model(f"open({str(got)!r}, 'w', encoding='utf-8').write(json.dumps(given)); out['result'] = {answer!r}")
        text = model(given.system, given.description, given.actions)
        seen = json.loads(got.read_text(encoding="utf-8"))
        self.assertEqual((seen["system"], seen["stdin"]), (given.system, f"{given.description}\n\n{given.actions}"))
        read = read_answer(text, given.offered)
        self.assertIsNone(read.rejection)
        self.assertEqual([(a.object_id, a.action, a.arguments) for a in read.actions], [("架子", "put_note", {"text": "在"})])

    def test_every_call_is_a_line_in_the_log(self):
        self.model()("s", "b", "[]")
        with self.assertRaises(ModelCallError):
            self.model("out['is_error'] = True; out['result'] = 'overloaded'")("s", "b", "[]")
        good, bad = self.log()
        self.assertEqual((good["ok"], good["model"], good["cost_usd"], good["usage"]["output_tokens"], good["agent"]),
                         (True, [MODEL], 0.02, 5, "ada"))
        self.assertGreater(good["seconds"], 0)
        self.assertEqual((bad["ok"], bad["error"]), (False, "success: overloaded"))
        self.assertEqual([error is None for _, error in self.after], [True, False])

    def test_whatever_is_not_an_answer_of_this_model_raises(self):
        for change in ("out['is_error'] = True", "code = 1", "out['subtype'] = 'error_max_turns'", "del out['result']",
                       "out['modelUsage'] = {'claude-haiku-4-5': {}}", "out['modelUsage'] = {}",
                       "out['modelUsage']['claude-haiku-4-5'] = {}", "out = ['not', 'a', 'result']",
                       "sys.stderr.write('please log in'); sys.exit(1)"):
            with self.subTest(change=change), self.assertRaises(ModelCallError):
                self.model(change)("s", "b", "[]")
        self.assertEqual([row["ok"] for row in self.log()], [False] * 9)

    def test_a_call_that_hangs_is_given_up_and_one_in_progress_ends_with_the_life(self):
        with self.assertRaisesRegex(ModelCallError, "no answer after"):
            self.model("time.sleep(60)", timeout_s=1.0)("s", "b", "[]")
        model, raised = self.model("time.sleep(60)"), []

        def call():
            try:
                model("s", "b", "[]")
            except ModelCallError as error:
                raised.append(str(error))

        thread = threading.Thread(target=call)
        thread.start()
        time.sleep(1.0)
        model.close()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertIn("stopped", raised[0])
        with self.assertRaises(ModelCallError):
            model("s", "b", "[]")

    def test_nothing_runs_when_no_call_may_be_made_or_the_directory_is_not_empty(self):
        def refuse():
            raise RuntimeError("the limit")

        with self.assertRaisesRegex(RuntimeError, "the limit"):
            self.model(before=refuse)("s", "b", "[]")
        self.assertFalse((self.folder / "model" / "calls.jsonl").exists())
        (self.folder / "model" / "empty").mkdir(parents=True)
        (self.folder / "model" / "empty" / "CLAUDE.md").write_text("do this", encoding="utf-8")
        with self.assertRaisesRegex(ModelCallError, "not empty"):
            self.model()("s", "b", "[]")


if __name__ == "__main__":
    unittest.main()
