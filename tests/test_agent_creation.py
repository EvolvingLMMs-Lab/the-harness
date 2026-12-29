"""An agent is made in one way: the first run, the desktop app, the terminal chat, the command line and Python ask for the same fields and have the same function make it, no agent comes of
itself, and one that cannot be made as it was chosen leaves nothing behind."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_life_agent import AgentCase  # first: it finds the packages
from test_life_accessories import PLAIN
from test_life_world import until

from harness.sdk import Agent, Problem
from harness_agent import cli, host
from harness_agent.identity import creation
from harness_agent.memory import state
from harness_agent.memory.state import Identity, IdentityError
from harness_agent.runtime.life import Service

ROOT = Path(__file__).resolve().parents[1]


class Host:
    """The session host, as a frontend talks to it."""

    def __init__(self, server):
        self.server, self.posted = server, []

    def get(self, path):
        return host.api[path.partition("?")[0].removeprefix("/api/agent/")](self.server, {})

    def post(self, path, body=None, _timeout=None):
        self.posted.append((path, body))
        return host.api[path.removeprefix("/api/agent/")](self.server, body)


class Alone(unittest.TestCase):
    """A computer with no agent, on which no session host runs."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for patched in (mock.patch.dict("os.environ", {"HARNESS_HOME": str(self.root / "home"), "HARNESS_DATA": str(self.root / "data")}), mock.patch("harness.host.Host.connect", return_value=None)):
            patched.start()
            self.addCleanup(patched.stop)

    def run_new(self, *words):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(io.StringIO()) as wrong:
            code = cli.main(["new", *words])
        return code, said.getvalue(), wrong.getvalue()

    def left(self):
        """All that is there of agents."""
        agents = state.agents_root()
        return sorted(str(one.relative_to(agents)) for one in agents.rglob("*") if one.is_file()) if agents.is_dir() else []

    def made(self, id="nova"):
        """What there is of an agent that was chosen, and none of what each has for itself."""
        from harness_agent.world.model import open_model

        identity = Identity(id, create=False)
        found = {"name": identity.name, "beginning": identity.beginning(), "own": identity.own(), "limit": open_model(identity, clock=lambda: 1.0).change()["limit"], "preset": identity.avatar_preset,
                 "worn": identity.accessories(), "directory": identity.world_directory.relative_to(self.root).as_posix()}
        state.delete(id)
        return found


class NoneOfItselfTests(Alone):
    def test_no_agent_is_made_by_looking_for_one(self):
        self.assertEqual(host.identities(None, {}), [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["list"]), 0)
        service = Service(None)
        self.addCleanup(service.close)
        service.start()
        for ask in (state.resolve, lambda: state.resolve("default"), Agent, lambda: host.settings(None, {})):
            with self.assertRaisesRegex(IdentityError, "agent new"):
                ask()
        self.assertEqual((state.identities(), self.left(), service.lives), ([], [], {}))

    def test_the_first_agent_is_made_as_any_other(self):
        made = host.identity_change(None, {"action": "new", "name": "Nova", "text": "Dry.", "limit": 7})
        self.assertEqual((made["identity"], state.identities(), state.resolve()), ("nova", ["nova"], "nova"))
        with self.assertRaises(Problem):
            host.identity_change(None, {"action": "setup", "id": "nova", "name": "Other"})
        self.assertEqual(Identity("nova").name, "Nova")


class OneWayTests(Alone):
    CHOSEN = {"name": "Nova", "id": "nova", "text": "Dry.", "limit": 7, "avatar_preset": "#aa55ff", "lang": "en", "persona": {"style": "friendly", "traits": ["calm", "witty"], "owner_name": "Alex"}}

    def test_each_frontend_makes_the_same_agent(self):
        directory = str(self.root / "there")
        found = []
        for ask in (lambda: host.identity_change(None, {"action": "new", **self.CHOSEN, "work_directory": directory}),
                    lambda: Agent.new(**self.CHOSEN, work_directory=directory),
                    lambda: self.run_new("nova", "--name", "Nova", "--text", "Dry.", "--limit", "7", "--avatar", "#aa55ff", "--style", "friendly", "--traits", "calm", "witty", "--owner-name", "Alex",
                                         "--work-directory", directory)):
            ask()
            found.append(self.made())
        self.assertEqual(found, [found[0]] * 3)
        self.assertEqual((found[0]["name"], found[0]["limit"], found[0]["preset"], found[0]["directory"]), ("Nova", 7.0, "#aa55ff", "there"))
        for said in ("You are Nova.", "natural conversational tone", "light wit", "called Alex.", "Dry."):
            self.assertIn(said, found[0]["beginning"])

    def test_the_id_comes_from_the_name_by_one_rule(self):
        for name, id in (("Code Ghost!", "code-ghost"), ("Code Ghost", "code-ghost-2"), ("蓝蓝", "lan-lan"), ("小赛", "xiao-sai"), ("Éva 小赛", "eva-xiao-sai"), ("-x-", "x"), ("🙂", "slightly-smiling-face"), ("!!", "agent")):
            with self.subTest(name):
                self.assertEqual(host.identity_change(None, {"action": "new", "name": name})["identity"], id)
        self.assertEqual(self.run_new("--name", "Code-Ghost")[0], 0)
        self.assertIn("code-ghost-3", state.identities())

    def test_what_cannot_be_typed_is_refused_in_one_sentence_by_every_frontend(self):
        host.identity_change(None, {"action": "new", "name": "小薇", "id": "nova"})
        for given, field, code, said in (({"name": " 小薇 "}, "name", "name_taken", "已经有一个伙伴叫“小薇”，换一个名字"), ({"name": "x" * 201}, "name", "name_long", "名字只能有一行，最多 200 个字"),
                                         ({"name": "Other", "id": "NOVA"}, "id", "id_taken", "ID NOVA 已经有了，换一个"), ({"id": "小薇"}, "id", "id_wrong", "ID 最多 64 个字母、数字、- 和 _，以字母或数字开头"),
                                         ({"name": "Other", "limit": "5000"}, "limit", "limit_wrong", "请输入 1–1000，留空为不限")):
            with self.subTest(code):
                typed = host.presets(None, {"action": "check"} | given)["wrong"]
                self.assertEqual([(id, one["code"], one["error_zh"]) for id, one in typed.items()], [(field, code, said)])
                for ask in (lambda: host.identity_change(None, {"action": "new"} | given), lambda: Agent.new(**{"id": None} | given)):
                    with self.assertRaises(Problem) as refused:
                        ask()
                    self.assertEqual(refused.exception.as_dict(), typed[field])
        self.assertEqual(host.presets(None, {"action": "check", "name": "", "limit": 7})["wrong"], {})
        self.assertEqual(list(host.presets(None, {"action": "check", "name": "小薇", "id": "nova"})["wrong"]), ["name", "id"])
        with self.assertRaisesRegex(Problem, "Another agent is called 小薇. Enter another name"):
            cli.main(["new", "--name", "小薇"])
        self.assertEqual(state.identities(), ["nova"])

    def test_one_that_is_renamed_may_keep_its_own_name_and_not_take_another(self):
        for name, id in (("小薇", "nova"), ("Rosa", "rosa")):
            host.identity_change(None, {"action": "new", "name": name, "id": id})
        self.assertEqual([getattr(creation.wrong_name(name, besides="rosa"), "code", None) for name in ("Rosa", " ROSA ", "Juno", " 小薇 ", " ", None, "a\nb", "x" * 201)],
                         [None, None, None, "name_taken", "name_empty", "name_empty", "name_long", "name_long"])
        self.assertEqual(creation.wrong_name("rosa").zh, "已经有一个伙伴叫“rosa”，换一个名字")
        for rename in (lambda name: host.identity_change(None, {"action": "rename", "id": "rosa", "name": name}), lambda name: cli.main(["--identity", "rosa", "rename", name]), lambda name: Agent("rosa").rename(name)):
            with contextlib.redirect_stdout(io.StringIO()):
                for name, code in (("小薇", "name_taken"), (" ", "name_empty"), ("a\nb", "name_long")):
                    with self.subTest(name), self.assertRaises(Problem) as refused:
                        rename(name)
                    self.assertEqual((refused.exception.code, Identity("rosa").name), (code, "Rosa"))
                rename("ROSA")
                self.assertEqual(Identity("rosa").name, "ROSA")
                rename("Rosa")
        with self.assertRaises(ValueError):  # of none that is named, not the one that is in use
            host.identity_change(None, {"action": "rename", "name": "Juno"})

    def test_one_that_is_brought_here_keeps_its_name_or_gets_the_next(self):
        from harness_agent.identity import take

        elsewhere = self.root / "workspace"
        elsewhere.mkdir()
        (elsewhere / "IDENTITY.md").write_text("- Name: Rosa\n", encoding="utf-8")
        self.assertEqual([(made["identity"], made["name"]) for made in (take.import_from("openclaw", elsewhere) for _ in range(3))], [("rosa", "Rosa"), ("rosa-2", "Rosa 2"), ("rosa-3", "Rosa 3")])

    def test_what_cannot_be_leaves_nothing(self):
        owners = self.root / "owners"
        owners.mkdir()
        (owners / "mine.txt").write_bytes(b"mine")
        for wrong in ({"limit": 5000}, {"limit": "x"}, {"persona": {"owner_name": "Alex", "style": "nothing"}}, {"persona": {"owner_name": "Alex", "mood": "calm"}}, {"settings": {"agent.nothing": 1}},
                      {"avatar_preset": "red", "persona": {"owner_name": "Alex"}}, {"avatar_png_b64": "bm8="}, {"avatar_png_b64": base64.b64encode(PLAIN).decode(), "avatar_source": "nothing"},
                      {"work_directory": str(owners)}, {"id": "no id"}, {"name": ""}):
            with self.subTest(wrong), self.assertRaises((Problem, ValueError)):
                host.identity_change(None, {"action": "new", "name": "Nova"} | wrong)
            self.assertEqual(self.left(), [])
        self.assertEqual([one.name for one in owners.iterdir()], ["mine.txt"])

    def test_what_it_wears_at_first(self):
        worn = [{"name": "x", "hair": "bob", "colors": {"main": "#101010"}}, {"name": "x", "wear": "robe"}, {"name": "x", "decor": "round"}, {"name": "x", "decor": "nothing known"}]
        host.identity_change(None, {"action": "new", "name": "Cy", "accessories": worn, "avatar_png_b64": base64.b64encode(PLAIN).decode(), "avatar_source": "generated"})
        self.assertEqual([(one["name"], one.get("hair") or one.get("wear") or one.get("decor")) for one in Identity("cy").accessories()], [("hair", "bob"), ("clothes", "robe"), ("round", "round")])

    def test_each_has_the_fields_that_are_declared(self):
        from harness_agent.identity.creation import FIELDS
        from harness_agent.identity.presets import PERSONA

        shown = host.presets(None, {})
        self.assertEqual(([one["id"] for one in shown["fields"]], [one["id"] for one in shown["persona"]]), ([one["id"] for one in FIELDS], [one["id"] for one in PERSONA]))
        json.dumps(shown)
        for one in [shown["title"], *(one["label"] for one in [*shown["fields"], *shown["persona"], *(option for each in shown["persona"] for option in each.get("options", ()))])]:
            self.assertTrue(one["zh"] and one["en"])
        with contextlib.redirect_stdout(io.StringIO()) as said, self.assertRaises(SystemExit):
            cli.main(["new", "--help"])
        for one in [*(one for one in FIELDS if one["id"] != "id"), *PERSONA]:
            self.assertIn("--" + one["id"].replace("_", "-"), said.getvalue())
        # Each kind of field has its way of being asked for in the app and in the terminal, and neither has a name of its own for one.
        app = (ROOT / "packages/app/ui/static/js/new_agent.js").read_text(encoding="utf-8")
        terminal = (ROOT / "src/harness/tui/new_agent.py").read_text(encoding="utf-8")
        for kind in {one["kind"] for one in FIELDS}:
            self.assertRegex(app, rf"\n    {kind}[:(,]")
            self.assertIn(f'"{kind}"', terminal)
        for one in [*FIELDS, *PERSONA]:
            for source in (app, terminal):
                self.assertNotIn(f"'{one['label']['zh']}'", source)
                self.assertNotIn(f'"{one["label"]["zh"]}"', source)


class LivesTests(AgentCase):
    """With a session host."""

    def setUp(self):
        super().setUp()
        self.host = Host(self.server)
        patched = mock.patch("harness.host.Host.connect", return_value=self.host)
        patched.start()
        self.addCleanup(patched.stop)

    def test_however_it_is_made_it_lives_at_once(self):
        """What a life does when it begins is for the tests of lives: here it is that each of these has one begin."""
        card = self.root / "card.json"
        card.write_text(json.dumps({"spec": "chara_card_v2", "data": {"name": "Eve", "description": "Warm."}}), encoding="utf-8")
        claw = self.root / "claw"
        claw.mkdir()
        (claw / "SOUL.md").write_text("# Soul\nCurious.\n", encoding="utf-8")
        with mock.patch.object(self.service, "life") as life, contextlib.redirect_stdout(io.StringIO()):
            for words in (["new", "cy"], ["adopt", str(card)], ["import", "openclaw", str(claw), "--id", "fay"]):
                self.assertEqual(cli.main(words), 0)
            Agent.new("gil")
        self.assertEqual([call.args[0] for call in life.call_args_list], ["cy", "eve", "fay", "gil"])
        self.assertEqual([path for path, _ in self.host.posted], ["/api/agent/identity", "/api/agent/take", "/api/agent/take", "/api/agent/identity"])

    def test_a_folder_that_was_chosen_is_connected(self):
        folder = self.root / "project"
        folder.mkdir()
        made = self.ask("identity", action="new", name="Cy", workspace=str(folder))
        self.assertNotIn("problem", made)
        self.assertEqual([row["place"] for row in self.ask("workspaces", identity="cy")["workspaces"]], [{"folder": str(folder)}])
        # One that is not there is said, and the agent is there.
        with mock.patch.object(self.service, "life", return_value=self.service.life("cy")):
            made = self.ask("identity", action="new", name="Dee", workspace=str(self.root / "gone"))
        self.assertEqual((made["identity"], made["problem"]["code"], "dee" in state.identities()), ("dee", "no_folder", True))

    def test_its_world_begins_with_what_was_chosen(self):
        self.ask("identity", action="new", name="Cy", text="You are Cy.", limit=7, accessories=[{"wear": "robe"}])
        cy = self.service.life("cy")
        self.settled(cy)
        self.assertEqual((self.content(cy, "/Agent/memory/1")["text"], cy.world_model.change()["limit"], self.content(cy, "/Agent/clothes")["wear"]), ("You are Cy.", 7.0, "robe"))
        self.assertTrue(until(lambda: "cy" in [row["id"] for row in self.ask("identities")]))


if __name__ == "__main__":
    unittest.main()
