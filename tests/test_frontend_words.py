"""What the desktop app, the terminal chat and the command line call things is declared once (harness/words.py), and what is composed of these names is the
same in each: the cases of `frontend_cases.json` are said here as the terminal chat and the command line say them, and in
packages/app/ui/static/js/frontend_words.test.mjs as the app does."""
import ast
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

import helpers  # noqa: F401

from harness import agent_text, requests, spending, words, workspaces
from harness.core.format import short

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads(Path(__file__).with_name("frontend_cases.json").read_text(encoding="utf-8"))
IDENTITIES = [{"id": "ada", "name": "Ada"}, {"id": "bo", "name": "Bo"}]


def quota(row, zh=False):
    (_, limit), (_, left) = spending.quota_rows(row, zh)
    return {"limit": limit, "left": left}


def typed(text):
    try:
        limit = spending.quota_limit(text)
    except ValueError:
        return "wrong"
    return "none" if limit is None else limit


SAID = {
    "judgment": agent_text.judgment_text, "value": agent_text.value_text, "call": agent_text.call_text,
    "rewrites": agent_text.rewrites_text, "result": agent_text.result_text, "life": agent_text.life_text, "channel": agent_text.channel_state, "messages": agent_text.messages_text,
    "participant": lambda by: agent_text.participant_text(by, "Ada", IDENTITIES), "cost": requests.cost,
    "always": lambda program: requests.always_text({"program": program}), "program": requests.program_text, "exact": requests.exact, "where": requests.where_text,
    "rule": lambda rule: {"on": requests.allowed(rule), "text": requests.rule_text(rule).split(" · ")[0]},
    "workspace": workspaces.state_of, "command": workspaces.became, "task": lambda state: words.word("task", state),
    "quota": quota, "typed quota": typed, "content": agent_text.content_of,
    "step": agent_text.step_text, "step words": agent_text.step_words, "work": agent_text.work_text, "took": agent_text.took_text,
    "short number": lambda count, language="en": short(count), "tokens": agent_text.tokens_text, "used": agent_text.used_text, "context": agent_text.context_text,
    "does": lambda path, program, language="en": agent_text.step_text({"path": path, "program": program, "arguments": {}}, language)["verb"],
}
# Those that are said in both languages outside the app: what a page of settings shows, the state in the status line, and what it did.
IN_CHINESE = {"life": lambda *given: agent_text.life_text(*given, language="zh"), "quota": lambda row: quota(row, True),
              **{name: lambda *given, say=SAID[name]: say(*given, language="zh") for name in ("step", "work", "took", "short number", "tokens", "used", "context", "does")}}


class FrontendWordsTests(unittest.TestCase):
    def test_every_case_is_said_as_the_app_says_it(self):
        self.assertEqual(sorted(SAID), sorted(CASES))
        for kind, rows in CASES.items():
            for row in rows:
                with self.subTest(kind, given=row["given"]):
                    self.assertEqual(SAID[kind](*row["given"]), row["en"])
                    if kind in IN_CHINESE:
                        self.assertEqual(IN_CHINESE[kind](*row["given"]), row["zh"])

    def test_a_node_does_a_call_a_wake_with_the_calls_before_it_or_nothing(self):
        call = {"path": "/App/chat", "program": "send", "arguments": {"text": "hi", "n": 2, "to": {"a": [1]}}}
        for action, said in ((call | {"kind": "call"}, {"name": "Call", "calls": ['/App/chat send(text: hi, n: 2, to: {"a":[1]})']}),
                             ({"kind": "wake", "before": [{"path": "/Agent", "program": "move", "arguments": {}}]}, {"name": "Wake the model", "calls": ["/Agent move"]}),
                             ({"kind": "nothing"}, {"name": "Nothing", "calls": []})):
            self.assertEqual(agent_text.action_text(action), said)

    def test_the_words_of_the_app_are_those_that_are_declared(self):
        found = subprocess.run([sys.executable, str(ROOT / "tools" / "words.py"), "--check"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(found.returncode, 0, found.stdout + found.stderr)

    def test_every_program_and_tool_is_of_a_kind_and_does_something_that_have_names(self):
        for kind, verb, *_ in (*(one for programs in words.PROGRAMS.values() for one in programs.values()), *words.OWN_TOOLS.values()):
            with self.subTest(kind=kind, verb=verb):
                self.assertIn(kind, words.KINDS)
                self.assertTrue(kind in words.WORDS["steps"] or kind in words.WORDS["object"])
                self.assertIn(verb, words.WORDS["step"])

    def test_no_group_of_words_is_declared_twice(self):
        """The later one would hold, and nothing would say so."""
        tree = ast.parse((ROOT / "src" / "harness" / "words.py").read_text(encoding="utf-8"))
        for table in (one for one in ast.walk(tree) if isinstance(one, ast.Dict)):
            names = [one.value for one in table.keys if isinstance(one, ast.Constant)]
            self.assertEqual(sorted(names), sorted(set(names)))

    def test_every_word_has_both_languages_with_the_same_places_to_fill(self):
        for group, names in words.WORDS.items():
            for name, both in names.items():
                with self.subTest(group=group, name=name):
                    self.assertTrue(all(both))
                    self.assertEqual(*(sorted(re.findall(r"{(\w+)}", text)) for text in both))

    def test_every_word_that_the_app_asks_for_is_declared(self):
        """A name that is not in the table is shown as it is: a word misspelt in a module would be seen only by a person."""
        for file in sorted((ROOT / "packages/app/ui/static/js").rglob("*.js")):
            for group, name in re.findall(r"\bword\('([^']+)', '([^']+)'", file.read_text(encoding="utf-8")):
                with self.subTest(file.name, group=group, name=name):
                    self.assertIn(name, words.WORDS.get(group, {}))

    def test_what_the_routes_gave_can_be_said(self):
        """The tree, the blackboard and the records in each situation, as the host gave them (test_agent_page_samples)."""
        samples = json.loads(Path(__file__).with_name("agent_page_samples.json").read_text(encoding="utf-8"))
        for name, pages in samples.items():
            with self.subTest(name):
                if tree := pages.get("behavior_tree"):
                    self.assertEqual(len(agent_text.tree_rows(tree)), len(tree["nodes"]))
                    self.assertTrue(all(agent_text.node_lines(node) for node in tree["nodes"]))
                if board := pages.get("blackboard"):
                    self.assertEqual([at for at, row in enumerate(agent_text.blackboard_rows(board)) if row.endswith("This tick")], sorted(board["came"]))
                for record in (pages.get("memory") or {}).get("records") or ():
                    self.assertTrue(agent_text.record_row(record).strip())
                    self.assertTrue(agent_text.record_lines(record))


if __name__ == "__main__":
    unittest.main()
