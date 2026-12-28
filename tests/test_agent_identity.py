"""Identities: a fixed id and a display name, the identity folder and key pair, migration
from the earlier layout, several
identities and the current one, the life lock, character cards."""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
from unittest import TestCase, mock
import zlib

import helpers  # noqa: F401  (source paths)
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))
from harness.sdk import Problem
from harness_agent.identity import cards
from harness_agent.memory import state
from harness_agent.safety import keys
from harness_agent.memory.state import Identity, IdentityError


def png_card(path, card, keyword="chara"):
    def chunk(kind, content):
        return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))
    text = keyword.encode() + b"\0" + base64.b64encode(json.dumps(card).encode())
    Path(path).write_bytes(cards.PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
                           + chunk(b"tEXt", text) + chunk(b"IDAT", zlib.compress(b"\0\0")) + chunk(b"IEND", b""))


class KeyTests(TestCase):
    def test_rfc8032_vector_and_round_trip(self):
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        self.assertEqual(keys.public_key(seed).hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        self.assertEqual(keys.sign(seed, b"").hex()[:32], "e5564300c360ac729086e2cc806e828a")
        seed, public = keys.generate()
        signature = keys.sign(seed, "身份".encode())
        self.assertTrue(keys.verify(public, "身份".encode(), signature))
        self.assertFalse(keys.verify(public, b"other", signature))


class IdentityTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "agents"
        self.addCleanup(self.temp.cleanup)

    def test_new_identity_layout_and_key_outside_its_folder(self):
        identity = state.create("work", display="工作助手", root=self.root)
        for name in ("IDENTITY.md", "identity.json", "sessions", "world/.harness-world"):
            self.assertTrue((identity.directory / name).exists(), name)
        for name in ("SOUL.md", "USER.md", "MEMORY.md", "memory", "library", "tree", "beginning.json", "workspace"):
            self.assertFalse((identity.directory / name).exists(), name)
        config = json.loads((identity.directory / "identity.json").read_text(encoding="utf-8"))
        self.assertEqual((config["schema"], config["format"], config["id"]), (1, 2, "work"))
        self.assertNotIn("seed", json.dumps(config))
        stored = json.loads((self.root / ".keys" / "work.json").read_text(encoding="utf-8"))
        self.assertEqual(keys.public_key(base64.b64decode(stored["seed"])), identity.public_key)
        self.assertTrue(keys.verify(identity.public_key, b"hello", identity.sign(b"hello")))
        self.assertTrue(identity.fingerprint.startswith("SHA256:"))
        self.assertNotIn("fingerprint", identity.to_dict())
        self.assertEqual(identity.name, "工作助手")

    def test_an_id_that_differs_only_in_case_is_refused_and_the_first_identity_stays(self):
        first = state.create("iris", display="First", root=self.root)
        (first.directory / "world" / "note.txt").write_text("keepsake", encoding="utf-8")
        with self.assertRaisesRegex(IdentityError, "'iris' exists already, and 'IRIS' differs from it only in case"):
            state.create("IRIS", display="Second", root=self.root)
        self.assertEqual(state.identities(self.root), ["iris"])
        self.assertEqual(Identity("iris", root=self.root, create=False).name, "First")
        self.assertEqual((first.directory / "world" / "note.txt").read_text(encoding="utf-8"), "keepsake")
        self.assertTrue((self.root / ".keys" / "iris.json").is_file())

    def test_a_creation_that_fails_removes_only_what_it_made(self):
        folder = self.root / "kept"
        folder.mkdir(parents=True)
        (folder / "note.txt").write_text("keepsake", encoding="utf-8")
        with mock.patch.object(Identity, "begin_with", side_effect=OSError("disk")), self.assertRaises(OSError):
            state.create("kept", root=self.root)
        self.assertEqual([one.name for one in folder.iterdir()], ["note.txt"])
        with mock.patch.object(Identity, "begin_with", side_effect=OSError("disk")), self.assertRaises(OSError):
            state.create("fresh", root=self.root)
        self.assertFalse((self.root / "fresh").exists())
        self.assertFalse((self.root / ".keys" / "fresh.json").exists())

    def test_an_adopted_identity_takes_an_id_that_no_spelling_of_another_has(self):
        from harness_agent.identity import take

        state.create("iris", root=self.root)
        self.assertEqual(take._free_id("Iris", self.root), "Iris-2")

    def test_rename_changes_the_display_name_only(self):
        identity = state.create("work", root=self.root)
        identity.rename("小助手 · 二号")
        again = Identity("work", root=self.root, create=False)
        self.assertEqual((again.id, again.name), ("work", "小助手 · 二号"))
        self.assertEqual(state.identities(self.root), ["work"])
        with self.assertRaises(ValueError):
            identity.rename("two\nlines")

    def test_a_name_with_any_line_break_is_refused_and_the_name_stays(self):
        identity = state.create("work", display="Work", root=self.root)
        before = (identity.directory / "IDENTITY.md").read_text(encoding="utf-8")
        for name in ("A\rB", "A\r\nB", "A\x0bB", "A\x0cB", "A\x85B", "A\u2028B", "A\u2029B"):
            with self.assertRaisesRegex(ValueError, "one line of 1-200 characters", msg=repr(name)):
                identity.rename(name)
            with self.assertRaisesRegex(ValueError, "one line of 1-200 characters", msg=repr(name)):
                state.create("other", display=name, root=self.root)
        self.assertEqual((identity.directory / "IDENTITY.md").read_text(encoding="utf-8"), before)
        self.assertEqual((identity.name, state.identities(self.root)), ("Work", ["work"]))
        identity.rename("  Normal\r\n")  # what is around a name is no part of it
        self.assertEqual(identity.name, "Normal")

    def test_resolve_never_guesses_between_several(self):
        self.assertEqual(state.resolve(root=self.root), "default")  # none yet: default is made
        self.assertEqual(state.resolve(root=self.root), "default")  # the only one
        state.create("work", root=self.root)
        with self.assertRaisesRegex(IdentityError, "several identities"):
            state.resolve(root=self.root)
        self.assertEqual(state.resolve(root=self.root, ask=lambda found: found[-1]), "work")
        self.assertEqual(state.resolve("default", root=self.root), "default")
        with self.assertRaisesRegex(IdentityError, "no identity 'nobody'"):
            state.resolve("nobody", root=self.root)
        state.use("work", root=self.root)
        self.assertEqual(state.resolve(root=self.root), "work")
        state.delete("work", root=self.root)
        self.assertIsNone(state.current(self.root))
        self.assertFalse((self.root / ".keys" / "work.json").exists())

    def test_delete_delegates_to_running_local_host_when_attached(self):
        from unittest import mock

        state.create("livebot", root=self.root)
        fake_host = mock.MagicMock()
        with mock.patch.object(state.Identity, "live", return_value={"attached": True, "holder": {"pid": 4242}}), \
             mock.patch("harness.sdk.Host.connect", return_value=fake_host), \
             mock.patch.object(state, "agents_root", return_value=self.root):
            state.delete("livebot")
        fake_host.post.assert_called_once_with("/api/agent/identities", {"action": "delete", "id": "livebot"})

    def test_delete_refuses_when_attached_without_running_host(self):
        from unittest import mock

        state.create("lockedbot", root=self.root)
        with mock.patch.object(state.Identity, "live", return_value={"attached": True, "holder": {"pid": 4242}}), \
             mock.patch("harness.sdk.Host.connect", return_value=None):
            with self.assertRaisesRegex(IdentityError, "alive in process 4242"):
                state.delete("lockedbot", root=self.root)
        self.assertTrue((self.root / "lockedbot").is_dir())

HOLD = """
import sys, time
sys.path[:0] = {paths!r}
from harness_agent.memory.state import Identity
Identity("work", root={root!r}).live()
print("holding", flush=True)
time.sleep(60)
"""


class CardTests(TestCase):
    def test_a_character_card_png_and_json(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"HARNESS_HOME": temp, "HARNESS_DATA": str(Path(temp) / "data")}):
            from harness_agent import cli

            png_card(Path(temp) / "card.png", {"name": "Yu", "description": "Calm.", "personality": "Brief."})
            (Path(temp) / "card.json").write_text(json.dumps({"data": {"name": "Yu", "description": "Calm."}}), encoding="utf-8")
            for file, avatar in (("card.png", True), ("card.json", False)):
                with self.subTest(file), mock.patch("builtins.print"):
                    self.assertEqual(cli.main(["new", file[5:], "--card", str(Path(temp) / file)]), 0)
                    made = Identity(file[5:], create=False)
                    self.assertEqual((made.name, made.avatar_info()["has_avatar"]), ("Yu", avatar))
                    self.assertIn("Calm.", made.beginning())


class LifeLockTests(TestCase):
    def test_one_identity_lives_in_one_host(self):
        with tempfile.TemporaryDirectory() as temp:
            root = str(Path(temp) / "agents")
            state.create("work", root=root)
            paths = [str(Path(helpers.ROOT) / "src"), str(Path(helpers.ROOT) / "packages" / "agent")]
            other = {**os.environ, "HARNESS_DATA": str(Path(temp) / "other-data")}
            holder = subprocess.Popen([sys.executable, "-c", HOLD.format(paths=paths, root=root)], env=other,
                                      stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(holder.stdout.readline().strip(), "holding")
                identity = Identity("work", root=root)
                with mock.patch.dict(os.environ, {"HARNESS_DATA": str(Path(temp) / "data")}):
                    with self.assertRaisesRegex(IdentityError, "alive in another host"):
                        identity.live()
                with mock.patch.dict(os.environ, {"HARNESS_DATA": str(Path(temp) / "other-data")}):
                    self.assertTrue(identity.live()["attached"])  # a frontend of the same host
            finally:
                holder.kill()
                holder.wait()
                holder.stdout.close()
            deadline = time.time() + 10
            while True:  # the system lets go of a dead holder's lock
                try:
                    with mock.patch.dict(os.environ, {"HARNESS_DATA": str(Path(temp) / "data")}):
                        claimed = identity.live()
                    break
                except IdentityError:
                    if time.time() > deadline:
                        raise
                    time.sleep(0.1)
            self.assertFalse(claimed["attached"])
            state.release(identity)


class CommandTests(TestCase):
    def run_agent(self, home, *words):
        environment = {**os.environ, "HARNESS_HOME": str(home), "HARNESS_DATA": str(Path(home) / "data"),
                       "PYTHONPATH": os.pathsep.join([str(Path(helpers.ROOT) / "src"),
                                                      str(Path(helpers.ROOT) / "packages" / "agent")]),
                       "PYTHONUTF8": "1"}
        code = "import sys; from harness_agent.cli import main; sys.exit(main(sys.argv[1:]))"
        return subprocess.run([sys.executable, "-c", code, *words], env=environment, capture_output=True, text=True,
                              encoding="utf-8", stdin=subprocess.DEVNULL)

    def test_commands_and_the_earlier_form(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(self.run_agent(home, "new", "default").returncode, 0)
            made = self.run_agent(home, "new", "work", "--name", "工作助手", "--json")
            self.assertEqual(json.loads(made.stdout)["name"], "工作助手")
            several = self.run_agent(home, "about")
            self.assertEqual(several.returncode, 2)
            self.assertIn("several identities", several.stderr)
            earlier = self.run_agent(home, "hello there")
            self.assertIn("ghost say", earlier.stderr)
            self.assertIn("several identities", earlier.stderr)
            self.assertEqual(self.run_agent(home, "use", "work").returncode, 0)
            about = json.loads(self.run_agent(home, "about", "--json").stdout)
            self.assertEqual((about["id"], about["current"]), ("work", True))
            self.assertNotIn("fingerprint", about)
            self.assertIn("fingerprint", json.loads(self.run_agent(home, "--json", "about", "-v").stdout))
            listed = json.loads(self.run_agent(home, "list", "--json").stdout)
            self.assertEqual([row["id"] for row in listed], ["default", "work"])
            self.assertEqual(self.run_agent(home, "delete", "work").returncode, 2)  # nobody to ask
            self.assertEqual(self.run_agent(home, "delete", "work", "--yes").returncode, 0)
            self.assertEqual(self.run_agent(home, "about", "--json").returncode, 0)  # the only one again


class TerminalTests(TestCase):
    def test_terminal_conversations_carry_the_identity(self):
        from harness import cli
        args = cli.parser(False).parse_args(["--identity", "work"])
        self.assertEqual(args.identity, "work")
        start = cli._starter(args)
        start.identity = {"id": "work", "name": "工作", "runtime": {"identity": "work"}}
        with mock.patch.object(cli, "_task", return_value=("host", "conversation")) as task,                 mock.patch("harness.model_list.select", return_value={"id": "m", "provider": "openrouter", "name": "m"}):
            start("hello")
        self.assertEqual(task.call_args.kwargs["runtime"], {"identity": "work"})

    def test_terminal_asks_and_names_the_identity(self):
        from harness import cli
        args = cli.parser(False).parse_args([])
        seen = {}

        def hook(name, ask):
            seen["picked"] = ask(["default", "work"])
            return {"id": seen["picked"], "name": "工作", "runtime": {"identity": seen["picked"]}}
        with mock.patch("harness.extensions.first", return_value=hook), mock.patch("builtins.input", return_value="2"):
            identity = cli._identity(args)
        self.assertEqual((seen["picked"], identity["name"]), ("work", "工作"))
        from harness.tui.chat import Chat
        chat = Chat.__new__(Chat)
        chat.identity = identity
        self.assertEqual(chat._identity_part(), "工作 (work)")


class HostApiTests(TestCase):
    def test_a_frontend_manages_identities(self):
        from harness_agent import host
        with tempfile.TemporaryDirectory() as home,                 mock.patch.dict(os.environ, {"HARNESS_HOME": home, "HARNESS_DATA": str(Path(home) / "data")}):
            host.identity_change(None, {"action": "new", "id": "work", "name": "工作"})
            host.identity_change(None, {"action": "new", "id": "play"})
            with self.assertRaises(IdentityError):
                host.worktrees(None, {})  # several, none chosen: a frontend names one
            host.identity_change(None, {"action": "use", "id": "play"})
            self.assertEqual(host.worktrees(None, {})["identity"], "play")
            rows = host.identity_change(None, {"action": "rename", "id": "work", "name": "小林"})
            self.assertEqual([(row["id"], row["name"], row["current"]) for row in rows],
                             [("play", "play", True), ("work", "小林", False)])
            self.assertEqual([row["id"] for row in host.identity_change(None, {"action": "delete", "id": "play"})],
                             ["work"])
            with self.assertRaises(Problem):
                host.identity_change(None, {"action": "steal", "id": "work"})

    def test_a_refused_id_or_name_is_named_as_that_and_not_as_an_avatar(self):
        from harness_agent import host
        with tempfile.TemporaryDirectory() as home,                 mock.patch.dict(os.environ, {"HARNESS_HOME": home, "HARNESS_DATA": str(Path(home) / "data")}):
            for body, code, words in (({"id": "space case", "name": "QA"}, "invalid_id", "start with a letter or digit"),
                                      ({"id": "_under"}, "invalid_id", "start with a letter or digit"),
                                      ({"name": "QA"}, "invalid_id", "start with a letter or digit"),
                                      ({"id": "toolong", "name": "a" * 201}, "invalid_name", "one line of 1-200 characters"),
                                      ({"id": "lines", "name": "A\rB"}, "invalid_name", "one line of 1-200 characters")):
                with self.assertRaises(Problem, msg=body) as refused:
                    host.identity_change(None, {"action": "new"} | body)
                self.assertEqual((refused.exception.code, refused.exception.fix), (code, ""), body)
                self.assertIn(words, refused.exception.reason)
            self.assertEqual(state.identities(), [])
            with self.assertRaises(Problem) as refused:  # what is wrong with the avatar is still said as that
                host.identity_change(None, {"action": "new", "id": "work", "avatar_source": "drawn"})
            self.assertEqual(refused.exception.code, "invalid_avatar")
            self.assertEqual(state.identities(), [])


class SdkTests(TestCase):
    def test_agent_is_the_packages(self):
        from harness import sdk
        with tempfile.TemporaryDirectory() as home, \
                mock.patch.dict(os.environ, {"HARNESS_HOME": home, "HARNESS_DATA": str(Path(home) / "data")}):
            Agent = sdk.Agent
            work = Agent.new("work", name="工作")
            self.assertEqual((work.id, work.name), ("work", "工作"))
            self.assertEqual(Agent().id, "work")
            Agent.new("play")
            with self.assertRaises(IdentityError):
                Agent()
            Agent.use("play")
            self.assertEqual(Agent().id, "play")
            self.assertEqual([row["id"] for row in Agent.list()], ["play", "work"])
