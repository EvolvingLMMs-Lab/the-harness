"""The command line on an agent of its own, over the routes of the host as every frontend goes: its quota, that it is stopped and goes on, a branch from any of the
messages, its behavior tree, its blackboard and its memory. The routes and the world are the real ones."""
import contextlib
import io
import json
import unittest
from unittest import mock

from test_life_chat import Routes, TalkCase  # first: it finds the packages
from test_life_world import until

from harness import agent_text
from harness.cli import GHOST_COMMANDS
from harness.problems import Problem
from harness.words import word
from harness_agent import cli
from harness_agent.sdk import Ghost


class GhostCommandTests(TalkCase):
    def setUp(self):
        super().setUp()
        self.routes, self.asked = Routes(self.server), []
        answer = self.routes._answer

        def answered(path, body):
            self.asked.append(path.rsplit("/", 1)[1])
            return answer(path, body)

        self.routes._answer = answered
        for name, value in (("harness_agent.frontends.connect", lambda: self.routes), ("harness_agent.cli.open_identity", lambda given=None: self.ada.identity)):
            patched = mock.patch(name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def run_(self, main, *words):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = main(list(words))
            except SystemExit as stopped:
                status = stopped.code
        return status, out.getvalue(), err.getvalue()

    def ghost(self, *words):
        status, out, err = self.run_(cli.main, *words)
        self.assertEqual(status, 0, err)
        return out

    def test_the_quota_is_changed_by_the_host(self):
        with mock.patch("harness_agent.world.model.Model.change", side_effect=AssertionError("the file of the quota was changed here")) as change:
            status, out, err = self.run_(cli.usage, "--limit", "0.5")
            self.assertEqual((status, change.called), (2, False))
            self.assertIn("Enter 1–1000, or leave empty for no limit", err)
        status, out, err = self.run_(cli.usage, "--limit", "3")
        self.assertEqual((status, self.asked), (0, ["usage", "usage"]), err)
        self.assertIn("24-hour limit: $3\nAvailable now: 100%", out)
        self.assertEqual(self.ask("usage")["quota"]["limit"], 3)
        self.assertIn("24-hour limit: No limit", self.run_(cli.usage, "--limit", "none")[1])
        self.assertEqual(json.loads(self.run_(cli.usage, "--json", "--range", "week")[1])["quota"], self.ask("usage")["quota"])

    def test_it_is_stopped_and_goes_on(self):
        self.assertEqual(self.ghost("pause"), f"ada · {word('life', 'paused')}\n")
        self.assertTrue(self.ada.paused)
        self.assertRegex(self.ghost("list"), rf"ada +ada +{word('life', 'paused')}\n")
        self.assertEqual(self.ghost("say", "later", "--no-wait"), "waits until ada goes on\n")
        self.assertNotIn(word("life", "paused"), self.ghost("resume"))
        self.assertNotIn(word("life", "paused"), self.ghost("list"))
        self.assertFalse(self.ada.paused)
        with mock.patch("harness_agent.sdk.Ghost._client", lambda ghost: self.client()):
            ghost = Ghost.__new__(Ghost)
            self.assertEqual((ghost.pause()["state"], self.ada.paused), ("paused", True))
            ghost.resume()
        self.assertFalse(self.ada.paused)

    def client(self):
        from harness_agent.frontends import Client
        return Client("ada")

    def test_a_branch_from_any_of_the_messages(self):
        for text in ("one", "two"):
            self.ghost("say", text, "--no-wait")
            self.assertTrue(until(lambda text=text: [row["text"] for row in self.ask("chat")["records"]][-1:] == [text]))
        listed = [line.split() for line in self.ghost("branch").splitlines()]
        self.assertEqual([line[-1] for line in listed], ["one", "two"])
        self.ghost("branch", listed[0][0], "instead", "--no-wait")
        self.assertTrue(until(lambda: any(row["kind"] == "branch" for row in self.ask("chats")["chats"])))
        branch = next(row for row in self.ask("chats")["chats"] if row["kind"] == "branch")
        self.assertEqual([row["text"] for row in self.ask("chat", chat=branch["chat"])["records"] if row["event"] == "user"][-1], "instead")
        self.assertEqual(branch["branched"]["seq"], int(listed[0][0]))
        self.assertIn("instead", self.ghost("chats").splitlines()[1])  # under the main one
        for words, why in ((("branch", "99", "x"), "no message 99"), (("branch", listed[0][0]), "nothing was given to say")):
            with self.assertRaisesRegex(Problem, why):
                self.run_(cli.main, *words)

    def test_the_tree_the_blackboard_and_the_memory_are_as_every_frontend_says_them(self):
        self.ghost("say", "hi", "--no-wait")
        self.assertTrue(until(lambda: self.ask("memory")["records"]))
        self.settled(self.ada)
        self.assertEqual(self.ghost("tree").splitlines(), agent_text.tree_rows(self.ask("behavior_tree")))
        shown, now = self.ghost("blackboard").splitlines(), agent_text.blackboard_rows(self.ask("blackboard"))
        self.assertEqual(len(shown), len(now))
        self.assertTrue(any(line.startswith("Remaining quota") for line in shown))
        self.assertIn(agent_text.record_row(self.ask("memory")["records"][0])[:160], self.ghost("memory"))
        self.assertIn("nodes", json.dumps(self.ask("behavior_tree")))
        self.assertEqual([node["node"] for node in json.loads(self.ghost("tree", "--json"))], [node["node"] for node in self.ask("behavior_tree")["nodes"]])

    def test_completion_offers_the_commands_there_are(self):
        self.assertEqual(sorted(GHOST_COMMANDS), sorted(cli.COMMANDS))


if __name__ == "__main__":
    unittest.main()
