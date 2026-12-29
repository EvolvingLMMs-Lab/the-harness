"""What is particular to one external agent is said in one place, `harness_external_agents.adapters`: the rest of the package treats every agent that speaks ACP alike."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/external-agents"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness.sdk import providers
from harness_external_agents.adapters import Adapter, ClaudeAdapter, CodexAdapter, adapter_of

PACKAGE = REPO / "packages/external-agents/harness_external_agents"
# `codex_config` is what `adapters` needs of Codex. The others speak no ACP: the sub-agents of a task and their hook, the services in the cloud, the files in which
# each product keeps its conversations, and the command line, which names whose hooks it forwards.
ELSEWHERE = {"adapters.py", "codex_config.py", "agents.py", "gate.py", "cloud.py", "observe.py", "cli.py"}


def names_an_agent(source: str) -> list[str]:
    """The names and texts of a module, without its comments and docstrings, that are of one agent."""
    tree = ast.parse(source)
    documentation = {id(node.body[0].value) for node in ast.walk(tree)
                     if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body and isinstance(node.body[0], ast.Expr)}
    said = [value for node in ast.walk(tree) if id(node) not in documentation for value in (
        [node.value] if isinstance(node, ast.Constant) else [node.id] if isinstance(node, ast.Name) else [node.attr] if isinstance(node, ast.Attribute)
        else [node.name] if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.alias)) else [node.module] if isinstance(node, ast.ImportFrom) else [])]
    return [one for one in said if isinstance(one, str) and any(name in one.lower() for name in ("claude", "codex"))]


class OnePlaceTests(unittest.TestCase):
    def test_no_other_module_asks_which_agent_it_is(self):
        found = {path.name: names for path in PACKAGE.glob("*.py") if path.name not in ELSEWHERE and (names := names_an_agent(path.read_text(encoding="utf-8")))}
        self.assertEqual(found, {})

    def test_what_is_found(self):
        self.assertEqual(names_an_agent('"""Of Claude."""\n# codex\nif "claude" in low: is_codex_agent(low)\n'), ["claude", "is_codex_agent"])


class AdapterTests(unittest.TestCase):
    def test_which_it_is(self):
        self.assertEqual({agent: type(adapter_of(f"acp:{agent}")) for agent in providers.AGENTS},
                         {"claude-acp": ClaudeAdapter, "codex-acp": CodexAdapter, "antigravity": Adapter, "grok-build": Adapter})
        self.assertEqual([type(adapter_of(agent)) for agent in ("acp:custom/my-codex", "acp:custom/mine", None)], [CodexAdapter, Adapter, Adapter])

    def test_an_agent_of_which_nothing_is_known_is_as_the_protocol_says(self):
        one, given = adapter_of("acp:custom/mine"), {"PATH": "x"}
        self.assertEqual((one.environment(["a"], given, "m"), one.with_instructions(["a"], given), one.with_whole_results(given, 5)), (given, (["a"], given), given))
        self.assertEqual((one.session_meta(["*"], kept=False), one.fingerprint(["a"], given), one.blobs({"name": "mine", "version": "9.9.9"}), one.blobs({})), ({}, None, frozenset(), frozenset()))

    def test_the_environment_that_is_given_stays_as_it_is(self):
        for agent in ("acp:claude-acp", "acp:codex-acp"):
            given = {"PATH": "x", "CODEX_PATH": "/codex", "CODEX_CONFIG": '{"model": "o3"}'}
            before, one = dict(given), adapter_of(agent)
            self.assertNotEqual(one.with_whole_results(one.environment(["a"], given, "m"), 5), before)
            self.assertEqual(given, before)

    def test_the_option_that_ends_the_turn_is_taken_only_if_there_is_no_other(self):
        ends, goes_on = ({"optionId": name, "kind": "reject_once"} for name in ("cancel", "decline"))
        always, allow = {"optionId": "never", "kind": "reject_always"}, {"optionId": "yes", "kind": "allow_once"}
        for agent, options, chosen in (("acp:codex-acp", [allow, ends, goes_on], "decline"), ("acp:codex-acp", [allow, ends], "cancel"), ("acp:antigravity", [ends, goes_on], "cancel"),
                                       ("acp:codex-acp", [allow, always], None)):
            with self.subTest(agent=agent, options=options):
                self.assertEqual(adapter_of(agent).refusal(options), chosen)


if __name__ == "__main__":
    unittest.main()
