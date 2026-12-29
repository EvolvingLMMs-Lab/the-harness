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
from unittest import TestCase, mock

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

    def test_an_identity_adopted_with_an_id_has_that_id(self):
        from harness_agent.identity import take
        from harness_agent.memory.state import IdentityError

        card = self.root / "card.json"
        card.write_text(json.dumps({"name": "Alba", "description": "Hiking guide"}), encoding="utf-8")
        self.assertEqual(take.adopt(str(card), id="lab_", log=lambda text: None)["identity"], "lab_")
        with self.assertRaisesRegex(IdentityError, "exists already"):
            take.adopt(str(card), id="lab_", log=lambda text: None)
        self.assertEqual(take.adopt(str(card), log=lambda text: None)["identity"], "Alba")

    def test_a_picture_cut_short_is_no_avatar_and_no_card(self):
        from harness_agent.identity import cards
        from harness_agent.memory import state

        whole = png()
        for cut in (whole[:40], whole[:-12]):  # inside a chunk; every chunk but IEND
            with self.subTest(len(cut)):
                with self.assertRaisesRegex(state.IdentityError, "not a whole PNG"):
                    state.create("cut", avatar_bytes=cut)
                self.assertNotIn("cut", state.identities())
                with self.assertRaisesRegex(ValueError, "not a whole PNG"):
                    cards.write(self.root / "cut.png", name="Cut", avatar=cut)
        state.create("whole", avatar_bytes=whole)

    def test_a_card_of_an_avatar_near_the_limit_is_adopted(self):
        from harness_agent.identity import cards, take
        from harness_agent.memory import state

        def chunk(kind, content):
            return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))
        whole = png()
        big = whole[:33] + chunk(b"zzZz", b"\0" * (2 * 1024 * 1024 - len(whole) - 12 - 100)) + whole[33:]  # 100 bytes under it
        state.create("big", display="Birch", text="A patient hiking guide.", avatar_bytes=big)
        written = take.share_card(state.Identity("big"), self.root / "big.png", confirm=lambda preview: True)
        self.assertGreater(Path(written["sent"]).stat().st_size, 2 * 1024 * 1024)
        adopted = state.Identity(take.adopt(written["sent"], id="pal", log=lambda text: None)["identity"])
        self.assertEqual(adopted.name, "Birch")
        avatar = (adopted.directory / "avatar.png").read_bytes()
        self.assertEqual(avatar, big)  # the picture, without the card it was in
        with self.assertRaisesRegex(ValueError, "without a character card"):
            cards.read(adopted.directory / "avatar.png")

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

    def test_the_key_of_an_identity_that_a_restore_replaces_is_kept_with_its_folder(self):
        """The restored identity gets the key of the backup under the same id: the key that was there goes aside with the folder."""
        from harness_agent.identity import take
        from harness_agent.memory import state

        identity, seed = self.identity()
        take.backup(identity, self.root / "yu.harness-backup", "correct horse")
        there = self.root / "there"
        with mock.patch.dict(os.environ, {"HARNESS_HOME": str(there), "HARNESS_DATA": str(there)}):
            other = state.create("yu", display="Another")
            key = there / "agents" / ".keys" / "yu.json"
            was = key.read_bytes()
            self.assertNotEqual(json.loads(was)["seed"], seed)
            with self.assertRaises(state.IdentityError):
                take.restore(self.root / "yu.harness-backup", "correct horse")
            self.assertEqual((key.read_bytes(), list(other.directory.glob("key*"))), (was, []))  # refused: nothing changed
            take.restore(self.root / "yu.harness-backup", "correct horse", replace=True)
            self.assertEqual(json.loads(key.read_bytes())["seed"], seed)
            aside, = (there / "agents").glob(".yu.before-restore-*")
            self.assertEqual((aside / "key.json").read_bytes(), was)
            self.assertEqual(state.display_name(aside), "Another")
            if os.name != "nt":
                self.assertEqual((aside / "key.json").stat().st_mode & 0o077, 0)
            self.assertEqual(state.identities(), ["yu"])

    def test_an_adopted_identity_begins_with_the_whole_text_whatever_its_first_line_is(self):
        """A text may begin with a heading of its own. Only the heading that an earlier version created the file with is none of it."""
        from harness_agent.identity import take
        from harness_agent.memory import state

        text = "# Speak only in haiku\nBe concise."
        take.share(state.create("poem", display="Poet", text=text), str(self.root / "out"), confirm=lambda preview: True, log=lambda text: None)
        take.adopt(str(self.root / "out" / "poem.tar.gz"), id="friend", log=lambda text: None)
        self.assertEqual(state.Identity("friend", create=False).beginning(), text)
        earlier = self.root / "earlier" / "identity" / "old"
        earlier.mkdir(parents=True)
        (earlier / "IDENTITY.md").write_text(state.identity_md("Old"), encoding="utf-8")
        (earlier / "SOUL.md").write_text(f"# Soul\n\n<!-- Who your agent is. -->\n\n{text}\n", encoding="utf-8")
        take.adopt(str(self.root / "earlier"), id="older", log=lambda text: None)
        self.assertEqual(state.Identity("older", create=False).beginning(), text)

    def test_an_adopted_identity_has_the_color_that_was_chosen_for_the_shared_one(self):
        """A color is no picture, so the package names it where the name is. An identity with the look that its id gives it names none."""
        from harness_agent.identity import take
        from harness_agent.memory import state

        for id, chosen, new in (("red", "#12ABCD", "#12abcd"), ("mint", "ghost-mint", "ghost-mint"), ("plain", None, None)):
            with self.subTest(id):
                seen = []
                sent = take.share(state.create(id, avatar_preset=chosen), str(self.root / "out"), confirm=lambda preview: seen.append(preview) or True,
                                  log=lambda text: None)["sent"]
                public = next(row["text"] for row in seen[0]["texts"] if row["file"].endswith("IDENTITY.md"))
                self.assertEqual(public, state.identity_md(id, new))
                take.adopt(sent, id=f"{id}-copy", log=lambda text: None)
                info = state.Identity(f"{id}-copy", create=False).avatar_info()
                if new is None:
                    self.assertEqual(info["avatar_source"], "generated")
                else:
                    self.assertEqual((info["avatar_preset"], info["avatar_source"]), (new, "preset"))
        # A picture goes as it is, and what is no color here is none for the new identity.
        identity, _ = self.identity()
        self.assertNotIn(b"Avatar", take.collect(identity)["IDENTITY.md"])
        other = self.root / "other" / "identity" / "odd"
        other.mkdir(parents=True)
        (other / "IDENTITY.md").write_text(state.identity_md("Odd", "a red hat"), encoding="utf-8")
        take.adopt(str(self.root / "other"), id="odd", log=lambda text: None)
        self.assertEqual(state.Identity("odd", create=False).avatar_info()["avatar_source"], "generated")

    def test_adopting_a_file_that_is_no_character_card_says_what_is_wrong_with_the_card(self):
        """A .json or .png file is given as a card: it is not looked for as an archive when it cannot be read as one."""
        from harness_agent import cli
        from harness_agent.identity import take
        from harness_agent.memory import state

        for name, content, said in (
                ("unnamed.json", b'{"spec":"chara_card_v3","data":{"description":"A guide"}}', "the character card has no name"),
                ("list.json", b"[1, 2]", "a character card is a JSON object"),
                ("broken.json", b"{not json", "broken.json is no character card"),
                ("plain.png", png(), "plain.png is a PNG without a character card inside")):
            with self.subTest(name):
                (self.root / name).write_bytes(content)
                with self.assertRaisesRegex(ValueError, f"^{said}"):
                    take.adopt(str(self.root / name), log=lambda text: None)
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    self.assertEqual(cli.main(["adopt", str(self.root / name)]), 2)
                self.assertTrue(errors.getvalue().startswith(f"the-harness agent adopt: {said}"), errors.getvalue())
                self.assertNotIn("archive", errors.getvalue())
        self.assertEqual(state.identities(), [])

    def test_a_character_card_is_written_only_to_a_name_that_adopting_reads_as_one(self):
        """A card is a .png or a .json file: another name is refused before anything is shown or written."""
        from harness_agent import cli
        from harness_agent.identity import cards, take

        identity, _ = self.identity()
        for name in ("yu.txt", "yu", "yu.tar.gz"):
            with self.subTest(name):
                asked = []
                with self.assertRaisesRegex(ValueError, r"a character card is a \.png or a \.json file"):
                    take.share_card(identity, self.root / name, confirm=lambda preview: asked.append(preview) or True)
                with self.assertRaisesRegex(ValueError, r"a character card is a \.png or a \.json file"):
                    cards.write(self.root / name, name="yu")
                self.assertEqual((asked, (self.root / name).exists()), ([], False))
        errors, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["share", "yu", "--card", "--to", str(self.root / "yu.txt"), "--yes"]), 2)
            self.assertEqual(cli.main(["share", "yu", "--card", "--to", str(self.root / "YU.JSON"), "--yes"]), 0)
            self.assertEqual(cli.main(["adopt", str(self.root / "YU.JSON"), "--id", "copy"]), 0)
        self.assertIn("a character card is a .png or a .json file", errors.getvalue())
        self.assertNotIn("yu.txt", out.getvalue())
