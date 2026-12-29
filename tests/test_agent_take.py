"""Taking an identity with you: a shared package holds its name, its avatar and the text its world began with, no key or credential, and its
preview lists every public text; adopting gives a new identity that begins with that text; a backup restored into another data directory
carries on, a wrong passphrase is refused; a retired identity says it moved; OpenClaw and Hermes agents come over without tokens."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tarfile
import tempfile
import zlib
from unittest import TestCase, mock, skipIf

import helpers  # noqa: F401  (source paths)

MODEL_KEY = "sk-or-v1-modelkey-0123456789abcdef"
CHANNEL_TOKEN = "qq-access-token-5f3e2a1b9c"
GROUP = "98765432"
OLD = "an earlier version kept this"


def png() -> bytes:
    """A 1x1 PNG."""
    def chunk(kind, content):
        return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\xff\x00\x00")) + chunk(b"IEND", b""))


def everything(folder) -> bytes:
    return b"\n".join(path.read_bytes() for path in sorted(Path(folder).rglob("*")) if path.is_file())


class Take(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name)
        self.here = self.root / "here"
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.here), "HARNESS_DATA": str(self.here)})
        self.env.start()

    def tearDown(self):
        from harness_agent.memory import state

        state._release_all()
        state._LIVES.clear()
        self.env.stop()
        self.folder.cleanup()

    def identity(self):
        """`yu`: a text, an avatar, what an earlier version left, a channel account with its token, and a model key on this computer."""
        from harness.sdk import Credentials
        from harness_agent.memory import state

        Credentials(self.here).keep("OPENROUTER_API_KEY", MODEL_KEY)
        identity = state.create("yu", display="小鱼", text=f"Calm and brief. Works in {Path.home() / 'work'}.")
        (identity.directory / "avatar.png").write_bytes(png())
        for name in ("SOUL.md", "skills/add_one/program.py", "memory/one.md"):  # of an earlier version
            (identity.directory / name).parent.mkdir(parents=True, exist_ok=True)
            (identity.directory / name).write_text(OLD, encoding="utf-8")
        (identity.directory / "channels").mkdir()
        (identity.directory / "channels" / "qq-10001.json").write_text(json.dumps(
            {"identity": "yu", "dm": "pairing", "groups": {GROUP: "mention"}, "owner": "10001",
             "access_token": CHANNEL_TOKEN}), encoding="utf-8")
        (identity.directory / "places.json").write_text(json.dumps(
            [{"id": "qq-10001", "kind": "space", "title": "QQ 10001",
              "address": f"ws://127.0.0.1:3001?access_token={CHANNEL_TOKEN}"}]), encoding="utf-8")
        seed = json.loads((identity.root / ".keys" / "yu.json").read_text(encoding="utf-8"))["seed"]
        return identity, seed

    def shared(self, identity, **options):
        from harness_agent.identity import take

        seen = []
        result = take.share(identity, str(self.root / "out"), confirm=lambda preview: seen.append(preview) or True,
                            log=lambda text: None, **options)
        unpacked = self.root / "unpacked"
        with tarfile.open(result["sent"]) as tar:
            tar.extractall(unpacked, filter="data")
        return result, seen[0], unpacked / "yu"

    def test_shared_package_has_no_key_or_credential_and_preview_lists_every_public_text(self):
        identity, seed = self.identity()
        result, preview, package = self.shared(identity)
        raw = everything(package)
        for secret in (seed, base64.b64decode(seed).hex(), MODEL_KEY, CHANNEL_TOKEN, GROUP, OLD):
            self.assertNotIn(secret.encode(), raw, secret)
        # Places of this computer become names (the README's adopt line names where it was sent).
        self.assertNotIn(str(Path.home()).encode(), everything(package / "identity"))
        self.assertNotIn(b"places.json", b"\n".join(p.name.encode() for p in package.rglob("*")))
        self.assertIn('identity = [ "yu" ]'.replace(" ", ""), (package / "package.toml").read_text(encoding="utf-8")
                      .replace(" ", ""))
        self.assertEqual({path.name for path in (package / "identity" / "yu").iterdir()}, {"IDENTITY.md", "SOUL.md", "avatar.png"})
        self.assertIn("Calm and brief", (package / "identity" / "yu" / "SOUL.md").read_text(encoding="utf-8"))
        # Every text in the package was in the preview, as it is there.
        texts = {row["file"]: row["text"] for row in preview["texts"]}
        for path in (package / "identity" / "yu").rglob("*"):
            if path.is_file() and path.suffix != ".png":
                relative = path.relative_to(package).as_posix()
                self.assertEqual(texts.get(relative), path.read_bytes().decode("utf-8"), relative)
        self.assertEqual(preview["other_files"], ["identity/yu/avatar.png"])
        self.assertIn("private key", preview["left_out"])
        self.assertTrue(result["install"].startswith("the-harness agent adopt "))

    def test_the_line_that_adopts_a_share_is_one_command_whatever_the_place_is_called(self):
        import shlex
        from harness_agent.identity import take

        identity, _ = self.identity()
        place = self.root / "Test 1 $HOME; it's.tar.gz"
        result = take.share(identity, str(place), confirm=lambda preview: True, log=lambda text: None)
        if os.name != "nt":
            self.assertEqual(shlex.split(result["install"]), ["the-harness", "agent", "adopt", result["sent"]])
            with tarfile.open(result["sent"]) as tar:
                readme = tar.extractfile("yu/README.md").read().decode("utf-8")
            self.assertIn(f"```sh\n{result['install']}\n```", readme)
            adopted = take.adopt(shlex.split(result["install"])[-1], log=lambda text: None)
            self.assertEqual(adopted["name"], "小鱼")
        self.assertEqual(shlex.split(take._one_word(result["sent"], windows=False)), [result["sent"]])
        self.assertEqual(take._one_word("https://github.com/someone/yu"), "https://github.com/someone/yu")
        self.assertEqual(take._one_word(r"C:\Users\a b\yu.tar.gz", windows=True), r'"C:\Users\a b\yu.tar.gz"')
        self.assertEqual(take._one_word(r"C:\Users\ab\yu.tar.gz", windows=True), r"C:\Users\ab\yu.tar.gz")

    def test_nothing_goes_without_consent_and_a_credential_stops_it(self):
        from harness_agent.identity import take

        identity, _ = self.identity()
        refused = take.share(identity, str(self.root / "out"), confirm=lambda preview: False, log=lambda text: None)
        self.assertTrue(refused["needs_consent"])
        self.assertFalse((self.root / "out").exists())
        identity.begin_with(f"my key is {MODEL_KEY}")
        with self.assertRaisesRegex(ValueError, "credential"):
            take.share(identity, str(self.root / "out"), confirm=lambda preview: True, log=lambda text: None)

    def test_character_card_holds_only_name_and_persona(self):
        from harness_agent.identity import cards, take

        identity, seed = self.identity()
        for name in ("yu.json", "yu.png"):
            result = take.share_card(identity, self.root / name, confirm=lambda preview: True)
            card = cards.read(result["sent"])
            self.assertEqual(card["name"], "小鱼")
            self.assertIn("Calm and brief", card["description"])
            raw = (self.root / name).read_bytes()
            for secret in (seed, MODEL_KEY, CHANNEL_TOKEN, GROUP, OLD):
                self.assertNotIn(secret.encode(), raw)

    def test_an_adopted_identity_is_new_and_begins_with_the_text(self):
        from harness_agent.identity import take
        from harness_agent.memory.state import Identity

        identity, _ = self.identity()
        result, _, package = self.shared(identity)
        for name in ("reactions.json", "memory/two.md", "skills/fetch/SKILL.md"):  # as a package of an earlier version has them
            file = package / "identity" / "yu" / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(OLD, encoding="utf-8")
        for source, id in ((result["sent"], "buddy"), (str(package), "pal")):
            with self.subTest(id):
                take.adopt(source, id=id, log=lambda text: None)
                new = Identity(id, create=False)
                self.assertNotEqual(new.fingerprint, identity.fingerprint)
                self.assertEqual((new.name, new.avatar_info()["has_avatar"]), ("小鱼", True))
                self.assertTrue(new.beginning().startswith("Calm and brief. Works in ~"))
                self.assertEqual(json.loads((new.directory / "adopted.json").read_text(encoding="utf-8"))["from"], source)
                self.assertNotIn(OLD.encode(), everything(new.directory))

    def test_backup_restored_elsewhere_carries_on_and_wrong_passphrase_fails(self):
        from harness_agent.identity import take
        from harness_agent.sdk import Agent
        from harness_agent.safety import keys

        identity, seed = self.identity()
        made = take.backup(identity, self.root / "yu.harness-backup", "correct horse", with_keys=True)
        blob = (self.root / "yu.harness-backup").read_bytes()
        for secret in (seed, MODEL_KEY, CHANNEL_TOKEN, OLD):
            self.assertNotIn(secret.encode(), blob)
        self.assertEqual(made["channels"], ["QQ 10001"])
        there = self.root / "there"
        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(there), "HARNESS_DATA": str(there)}):
            with self.assertRaisesRegex(ValueError, "passphrase is wrong"):
                take.restore(self.root / "yu.harness-backup", "wrong horse")
            self.assertFalse((there / "agents" / "yu").exists())
            restored = take.restore(self.root / "yu.harness-backup", "correct horse")
            self.assertEqual(restored["channels"], ["QQ 10001"])
            self.assertEqual(restored["model_keys"], ["OPENROUTER_API_KEY"])
            agent = Agent("yu")
            self.assertEqual(agent.name, "小鱼")
            self.assertEqual(agent.fingerprint, identity.fingerprint)
            self.assertEqual((agent.folder / "memory" / "one.md").read_text(encoding="utf-8"), OLD)
            self.assertEqual(agent._identity.beginning(), identity.beginning())
            signature = agent._identity.sign(b"hello")
            self.assertTrue(keys.verify(identity.public_key, b"hello", signature))
            self.assertEqual(json.loads((there / "agents" / ".keys" / "yu.json").read_text(encoding="utf-8"))["seed"], seed)
            self.assertIn(CHANNEL_TOKEN, (there / "agents" / "yu" / "channels" / "qq-10001.json").read_text(encoding="utf-8"))
            agent._identity.live()  # it lives there now

    @skipIf(os.name == "nt", "a file has no permission to execute there")
    def test_a_restored_script_of_the_agent_can_be_executed(self):
        from harness_agent.identity import take
        from harness_agent.memory import state

        for id, chosen in (("at-default", None), ("in-chosen", self.root / "box of in-chosen")):
            with self.subTest(id):
                identity = state.create(id, work_directory=chosen)
                work = identity.world_directory
                (work / "bin").mkdir()
                for name, mode in (("bin/go", 0o755), ("notes.txt", 0o644)):
                    (work / name).write_text("#!/bin/sh\necho restored\n", encoding="utf-8")
                    (work / name).chmod(mode)
                take.backup(identity, self.root / f"{id}.harness-backup", "correct horse")
                state.delete(id)
                restored = state.Identity(take.restore(self.root / f"{id}.harness-backup", "correct horse")["identity"], create=False)
                again = restored.world_directory
                self.assertEqual((again / "bin" / "go").read_text(encoding="utf-8"), "#!/bin/sh\necho restored\n")
                self.assertTrue(os.access(again / "bin" / "go", os.X_OK))
                self.assertEqual((again / "bin" / "go").stat().st_mode & 0o111, ((again / "notes.txt").stat().st_mode & 0o444) >> 2)
                self.assertFalse((again / "notes.txt").stat().st_mode & 0o111)

    def test_restore_over_an_identity_that_a_host_holds_is_done_by_that_host(self):
        """The host that has the world of an identity open closes it before the folder is set aside, and begins the restored one."""
        from types import SimpleNamespace
        from harness_agent import host
        from harness_agent.identity import take
        from harness_agent.memory import state
        from harness_agent.memory.state import Identity, IdentityError

        identity, _ = self.identity()
        file = self.root / "yu.harness-backup"
        take.backup(identity, file, "correct horse")
        identity.rename("Changed since")
        state._release_all()
        state._LIVES.clear()
        steps = []

        class _FakeService:
            def close_life(self, ident_id):
                steps.append(("closed", ident_id, Identity(ident_id, create=False).name))

            def life(self, ident_id):
                steps.append(("begun", ident_id, Identity(ident_id, create=False).name))

        server = SimpleNamespace(background={"agent": _FakeService()})

        def route(path, body, timeout=None):  # the host that runs: a path names the handler that answers it
            self.assertTrue(path.startswith("/api/agent/"), path)
            return host.api[path[len("/api/agent/"):]](server, body)

        running = mock.MagicMock()
        running.post.side_effect = route
        held = mock.patch.object(Identity, "live", lambda found: {"attached": True, "holder": {"pid": 4242}})
        with held, mock.patch("harness.sdk.Host.connect", return_value=None):
            with self.assertRaisesRegex(IdentityError, "alive in process 4242"):
                take.restore(file, "correct horse", replace=True)
        self.assertEqual(Identity("yu", create=False).name, "Changed since")   # nothing was set aside
        self.assertEqual(list((self.here / "agents").glob(".yu.before-restore-*")), [])
        with held, mock.patch("harness.sdk.Host.connect", return_value=running):
            with self.assertRaisesRegex(ValueError, "passphrase is wrong"):
                take.restore(file, "wrong horse", replace=True)
            self.assertEqual(steps, [])
            restored = take.restore(file, "correct horse", replace=True)
        self.assertEqual(steps, [("closed", "yu", "Changed since"), ("begun", "yu", "小鱼")])
        self.assertEqual((restored["identity"], restored["name"]), ("yu", "小鱼"))
        self.assertEqual(len(list((self.here / "agents").glob(".yu.before-restore-*"))), 1)

    def test_two_restores_at_once_run_one_after_the_other_and_leave_every_folder_whole(self):
        """The second of two restores over one identity waits for the first: it never sets aside a folder that is half there."""
        import shutil
        import threading
        import time
        from harness_agent.identity import take
        from harness_agent.memory import state
        from harness_agent.memory.state import Identity

        identity, _ = self.identity()
        for number in range(20):
            (identity.world_directory / f"note-{number}.txt").write_text("kept", encoding="utf-8")
        file = self.root / "yu.harness-backup"
        take.backup(identity, file, "correct horse")
        identity.rename("Changed since")
        state._release_all()
        state._LIVES.clear()
        copy, calls = shutil.copytree, []

        def slowly(source, target, *more, **options):  # the folder is there before what it holds, as it is while a large one is copied
            if more or Path(target) != state.agents_root() / "yu":  # a folder in it, which copytree copies by itself
                return copy(source, target, *more, **options)
            calls.append(target)
            Path(target).mkdir()
            if len(calls) == 1:
                time.sleep(1.2)  # into the next second, which names the folder set aside
            return copy(source, target, dirs_exist_ok=True, **options)

        results = []

        def restore():
            try:
                results.append(take.restore(file, "correct horse", replace=True)["name"])
            except Exception as error:
                results.append(error)

        with mock.patch.object(take.shutil, "copytree", slowly):
            first, second = threading.Thread(target=restore), threading.Thread(target=restore)
            first.start()
            time.sleep(0.3)
            second.start()
            first.join(30)
            second.join(30)
        self.assertEqual(results, ["小鱼", "小鱼"])
        agents = self.here / "agents"
        aside = sorted(agents.glob(".yu.before-restore-*"))
        self.assertEqual(len(aside), 2)
        for folder in (agents / "yu", *aside):
            self.assertTrue((folder / "identity.json").is_file() and (folder / "IDENTITY.md").is_file(), folder)
            self.assertEqual(len(list((folder / "world").glob("note-*.txt"))), 20, folder)
        self.assertEqual(sorted(state.display_name(folder) for folder in aside), ["Changed since", "小鱼"])
        self.assertEqual(Identity("yu", create=False).name, "小鱼")

    def test_retired_identity_says_it_moved(self):
        from harness_agent.identity import take
        from harness_agent.memory import state
        from harness_agent.sdk import Agent
        from harness_agent.memory.state import IdentityError

        identity, _ = self.identity()
        take.retire(identity)
        with self.assertRaisesRegex(IdentityError, "moved to another computer"):
            Agent("yu")
        with self.assertRaisesRegex(IdentityError, "moved"):
            identity.live()
        state.use("yu")
        with self.assertRaisesRegex(IdentityError, "moved"):
            state.resolve()
        from harness_agent import cli
        self.assertEqual(cli.main(["about", "--identity", "yu"]), 2)

    def test_unretire_restores_retired_identity_and_clears_paused(self):
        from harness_agent.identity import take
        from harness_agent.memory import state
        from harness_agent.sdk import Agent
        from harness_agent.memory.state import IdentityError

        identity, _ = self.identity()
        state.save(identity.directory / "life-state.json", {"paused": True, "paused_since": 123.0})
        take.retire(identity, notify_host=False)
        self.assertTrue((identity.directory / state.RETIRED).exists())
        self.assertTrue(identity.to_dict().get("moved"))
        with self.assertRaisesRegex(IdentityError, "unretire yu"):
            Agent("yu")

        res = take.unretire(identity, notify_host=False)
        self.assertEqual(res["unretired"], "yu")
        self.assertTrue(res["was_retired"])
        self.assertFalse((identity.directory / state.RETIRED).exists())
        self.assertFalse(identity.to_dict().get("moved", False))
        life_state = state.read(identity.directory / "life-state.json", {})
        self.assertFalse(life_state.get("paused"))
        self.assertIsNone(life_state.get("paused_since"))
        self.assertEqual(Agent("yu").id, "yu")
        identity.live()

        again = take.unretire(identity, notify_host=False)
        self.assertFalse(again["was_retired"])

    def test_cli_and_sdk_unretire(self):
        from harness_agent import cli
        from harness_agent.identity import take
        from harness_agent.sdk import Agent

        identity, _ = self.identity()
        take.retire(identity, notify_host=False)
        console = io.TextIOWrapper(io.BytesIO(), encoding="gbk")  # its code page lacks ✓
        with contextlib.redirect_stdout(console):
            self.assertEqual(cli.main(["unretire", "yu"]), 0)
        self.assertEqual(Agent("yu").id, "yu")

        take.retire(identity, notify_host=False)
        res = Agent.unretire("yu")
        self.assertTrue(res["was_retired"])
        self.assertEqual(Agent("yu").id, "yu")

    def test_host_take_retire_and_unretire_lifecycle(self):
        from types import SimpleNamespace
        from harness_agent import host
        from harness_agent.memory import state
        from harness_agent.memory.state import IdentityError

        identity, _ = self.identity()
        closed = []
        resumed = []

        class _FakeLife:
            def __init__(self, ident):
                self.identity = ident
                self.paused = True
                self.alive = True
            def resume(self):
                self.paused = False
                resumed.append(self.identity.id)

        class _FakeService:
            def __init__(self):
                self.lives = {"yu": _FakeLife(identity)}
            def close_life(self, ident_id):
                closed.append(ident_id)
                self.lives.pop(ident_id, None)
            def life(self, ident_id):
                state.check_here(identity.directory)
                live = _FakeLife(identity)
                self.lives[ident_id] = live
                return live

        server = SimpleNamespace(background={"agent": _FakeService()})

        retired = host.take(server, {"identity": "yu", "action": "retire"})
        self.assertEqual(retired["retired"], "yu")
        self.assertTrue(retired["paused_in_host"])
        self.assertEqual(closed, ["yu"])
        self.assertTrue((identity.directory / state.RETIRED).exists())

        # Read-only settings GET works for retired identities so Settings UI renders cleanly; writes stay blocked.
        got = host.settings(server, {"identity": "yu"})
        self.assertEqual(got["identity"], "yu")
        self.assertIn("values", got)
        with self.assertRaises(IdentityError):
            host.settings(server, {"identity": "yu", "key": "agent.model", "value": "any"})

        re_enabled = host.take(server, {"identity": "yu", "action": "unretire"})
        self.assertEqual(re_enabled["unretired"], "yu")
        self.assertTrue(re_enabled["was_retired"])
        self.assertTrue(re_enabled["resumed_in_host"])
        self.assertEqual(resumed, ["yu"])
        self.assertFalse((identity.directory / state.RETIRED).exists())

    def test_openclaw_comes_over_without_tokens(self):
        from harness_agent.identity import take
        from harness_agent.memory.state import Identity

        workspace = self.root / ".openclaw" / "workspace"
        (workspace / "memory").mkdir(parents=True)
        (workspace / "skills" / "weather").mkdir(parents=True)
        (workspace / "SOUL.md").write_text("# SOUL\n\nDry humour, short answers.\n", encoding="utf-8")
        (workspace / "IDENTITY.md").write_text("# IDENTITY\n\n- **Name:** Claw\n- **Emoji:** 🦞\n", encoding="utf-8")
        (workspace / "USER.md").write_text("# USER\n\nLives in Toronto.\n", encoding="utf-8")
        (workspace / "MEMORY.md").write_text("# MEMORY\n\n- Prefers tea.\n- Uses Linux.\n", encoding="utf-8")
        (workspace / "memory" / "2026-11-20.md").write_text("Fixed the CI together.\n", encoding="utf-8")
        (workspace / "skills" / "weather" / "SKILL.md").write_text(
            "---\nname: weather\ndescription: the forecast\n---\n\nAsk wttr.in.\n", encoding="utf-8")
        (self.root / ".openclaw" / "credentials").mkdir()
        (self.root / ".openclaw" / "credentials" / "telegram.json").write_text(json.dumps({"token": CHANNEL_TOKEN}),
                                                                           encoding="utf-8")
        (self.root / ".openclaw" / "openclaw.json").write_text(json.dumps({"channels": {"token": CHANNEL_TOKEN}}),
                                                               encoding="utf-8")
        result = take.import_from("openclaw", workspace)
        identity = Identity(result["identity"], create=False)
        self.assertEqual(identity.name, "Claw")
        self.assertEqual(identity.beginning(), "Dry humour, short answers.")
        for left in ("Toronto", "Prefers tea", "the forecast"):
            self.assertNotIn(left.encode(), everything(self.here))
        self.assertNotIn(CHANNEL_TOKEN.encode(), everything(self.here))
        self.assertIn("openclaw gateway stop", result["suggest"])

    def test_hermes_comes_over_without_tokens(self):
        from harness_agent.identity import take
        from harness_agent.memory.state import Identity

        profile = self.root / ".hermes" / "profiles" / "coder"
        (profile / "memories").mkdir(parents=True)
        (profile / "skills" / "devops" / "deploy").mkdir(parents=True)
        (profile / "SOUL.md").write_text("You are a careful coding assistant.\n", encoding="utf-8")
        (profile / "profile.yaml").write_text("display_name: Hermes Coder\n", encoding="utf-8")
        (profile / "memories" / "MEMORY.md").write_text("Project uses uv.\n§\nTests run with pytest -q.\n",
                                                        encoding="utf-8")
        (profile / "memories" / "USER.md").write_text("Name is Sam.\n", encoding="utf-8")
        (profile / "skills" / "devops" / "deploy" / "SKILL.md").write_text(
            "---\nname: deploy\ndescription: ship it\n---\n\nRun the deploy script.\n", encoding="utf-8")
        (profile / ".env").write_text(f"TELEGRAM_BOT_TOKEN={CHANNEL_TOKEN}\nOPENROUTER_API_KEY={MODEL_KEY}\n",
                                      encoding="utf-8")
        (profile / "auth.json").write_text(json.dumps({"oauth": CHANNEL_TOKEN}), encoding="utf-8")
        (profile / "config.yaml").write_text(f"telegram:\n  token: {CHANNEL_TOKEN}\n", encoding="utf-8")
        result = take.import_from("hermes", profile)
        identity = Identity(result["identity"], create=False)
        self.assertEqual(identity.name, "Hermes Coder")
        self.assertEqual(identity.beginning(), "You are a careful coding assistant.")
        raw = everything(self.here)
        self.assertNotIn(CHANNEL_TOKEN.encode(), raw)
        self.assertNotIn(MODEL_KEY.encode(), raw)
        self.assertNotIn(b"Name is Sam", raw)
