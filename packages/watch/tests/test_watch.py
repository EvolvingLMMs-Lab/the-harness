"""The watch spaces against local git repositories and canned API answers: what is new, what is
told once, and how a service that does not answer is told."""

import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_space import Participant, generate_key

from harness.sdk import hidden_window_kwargs

from harness_watch import feed
from harness_watch.huggingface import HuggingFace, main as huggingface_main
from harness_watch.overleaf import Overleaf, main as overleaf_main, parse_projects, run_git
from harness_watch.wandb import WandB, main as wandb_main, wandb_key

PACKAGE = Path(__file__).resolve().parents[1]
PROJECT = "0123456789abcdef01234567"


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, **hidden_window_kwargs())


class OverleafTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.paper = root / "remotes" / PROJECT
        self.paper.mkdir(parents=True)
        git("init", "-q", "-b", "master", cwd=self.paper)
        git("config", "user.name", "Ana", cwd=self.paper)
        git("config", "user.email", "ana@example.com", cwd=self.paper)
        self.commit("main.tex", "first")
        self.source = Overleaf({"paint": PROJECT}, mirrors=root / "mirrors", remote=str(root / "remotes" / "{}"))

    def tearDown(self):
        self.folder.cleanup()

    def commit(self, name, text):
        (self.paper / name).parent.mkdir(parents=True, exist_ok=True)
        (self.paper / name).write_text(text, encoding="utf-8")
        git("add", "-A", cwd=self.paper)
        git("commit", "-q", "-m", f"edit {name}", cwd=self.paper)

    def test_new_commits_are_one_item_with_their_files(self):
        seen = {}
        self.assertEqual(self.source.take(seen), [], "the first head is the starting point")
        self.assertEqual(self.source.take(seen), [])
        self.assertFalse((Path(self.folder.name) / "mirrors").exists(), "nothing is copied while nothing changed")
        self.commit("sec/intro.tex", "intro")
        self.commit("sec/method.tex", "method")
        [item] = self.source.take(seen)
        self.assertEqual((item.within, item.data["commits"], item.data["authors"]), ([{"kind": "project", "id": PROJECT, "name": "paint"}], 2, ["Ana"]))
        self.assertEqual(sorted(item.data["files"]), ["sec/intro.tex", "sec/method.tex"])
        self.assertTrue(item.text.startswith("Overleaf paint: 2 new commit(s) by Ana; changed sec/"))
        self.assertEqual(self.source.take(seen), [])
        self.commit("main.tex", "second")
        [item] = self.source.take(seen)
        self.assertEqual(item.data["files"], ["main.tex"], "a later change is fetched into the same copy")

    def test_file_names_with_spaces_stay_whole(self):
        seen = {}
        self.source.take(seen)
        self.commit("figures/arch overview.png", "png")
        [item] = self.source.take(seen)
        self.assertEqual(item.data["files"], ["figures/arch overview.png"])

    def test_an_unreachable_project_fails_the_poll(self):
        self.source.projects = {"gone": "f" * 24}
        with self.assertRaises(feed.WatchError):
            self.source.take({})

    def test_one_failing_project_is_told_and_the_others_still_count(self):
        seen = {}
        self.source.projects = {"paint": PROJECT, "gone": "f" * 24}
        self.assertEqual(self.source.take(seen), [])
        self.assertIn("1 of 2 projects failed: gone:", self.source.problem)
        self.commit("main.tex", "second")
        [item] = self.source.take(seen)
        self.assertEqual(item.data["project"], "paint")
        self.source.projects = {"paint": PROJECT}
        self.source.take(seen)
        self.assertIsNone(self.source.problem, "a poll with no failure clears it")

    def test_git_without_credentials_is_not_signed_in(self):
        for text in ("fatal: could not read Username for 'https://git.overleaf.com': terminal prompts disabled",
                     "remote: HTTP Basic: Access denied\nfatal: unable to access: The requested URL returned error: 401",
                     "fatal: unable to access: The requested URL returned error: 403"):
            failed = subprocess.CompletedProcess([], 128, "", text)
            with patch("harness_watch.overleaf.subprocess.run", return_value=failed):
                with self.assertRaises(feed.WatchError) as caught:
                    run_git(["ls-remote", "x"])
            self.assertEqual(caught.exception.code, "watch.missing", text)
        failed = subprocess.CompletedProcess([], 128, "", "fatal: repository 'x' not found (4013 bytes)")
        with patch("harness_watch.overleaf.subprocess.run", return_value=failed):
            with self.assertRaises(feed.WatchError) as caught:
                run_git(["ls-remote", "x"])
        self.assertEqual(caught.exception.code, "watch.failed")

    def test_projects_are_ids_links_or_named(self):
        self.assertEqual(parse_projects(f"paint={PROJECT}, https://www.overleaf.com/project/{'a' * 24}"),
                         {"paint": PROJECT, "a" * 24: "a" * 24})
        with self.assertRaises(ValueError):
            parse_projects("not-a-project")


class HuggingFaceTest(unittest.TestCase):
    def test_each_notification_once_and_none_from_before(self):
        old = {"discussionEventId": "e1", "type": "repo", "repo": {"name": "me/m", "type": "model"},
               "discussion": {"num": 1, "title": "Old"}}
        answers = [
            {"notifications": [old]},
            {"notifications": [
                {"discussionEventId": "e4", "type": "post", "post": {"slug": "123", "title": "New model",
                                                                     "authorName": "bo"}},
                {"discussionEventId": "e3", "type": "paper", "paper": {"_id": "2612.00001", "title": "Seeing Sound"}},
                {"discussionEventId": "e2", "type": "repo", "repo": {"name": "me/d", "type": "dataset"},
                 "discussion": {"num": 3, "title": "Broken split", "isPullRequest": False}},
                old]},
        ]
        sent = []

        def get(url, headers, body=None):
            sent.append(headers["Authorization"])
            return answers.pop(0)

        source, seen = HuggingFace(get=get, token=lambda: "t0k"), {}
        self.assertEqual(source.take(seen), [])
        repo, paper, post = source.take(seen)
        self.assertEqual(([one["id"] for one in repo.within], repo.text), (["datasets/me/d", "datasets/me/d#3"], "Hugging Face dataset me/d: discussion #3 'Broken split'"))
        self.assertEqual(repo.data["url"], "https://huggingface.co/datasets/me/d/discussions/3")
        self.assertEqual((paper.within, paper.data["url"]), ([], "https://huggingface.co/papers/2612.00001"))
        self.assertEqual(post.data["url"], "https://huggingface.co/posts/bo/123")
        self.assertEqual(sent, ["Bearer t0k", "Bearer t0k"])


def runs(*rows):
    edges = [{"node": {"name": n, "displayName": n, "state": s}} for n, s in rows]
    return {"data": {"project": {"runs": {"edges": edges}}}}


class WandBTest(unittest.TestCase):
    def test_a_run_is_told_once_when_it_ends(self):
        projects = {"data": {"models": {"edges": [{"node": {"name": "paint"}}]}}}
        answers = [projects, runs(("r1", "finished"), ("r2", "running")),
                   projects, runs(("r1", "finished"), ("r2", "crashed"), ("r3", "finished")),
                   projects, runs(("r1", "finished"), ("r2", "crashed"), ("r3", "finished"))]
        bodies = []

        def get(url, headers, body=None):
            self.assertTrue(headers["Authorization"].startswith("Basic "))
            bodies.append(body)
            return answers.pop(0)

        source, seen = WandB(entity="ji", get=get, key=lambda: "k"), {}
        self.assertEqual(source.take(seen), [], "runs that ended before are not told")
        r3, r2 = source.take(seen)
        self.assertEqual((r2.text, [one["id"] for one in r2.within]), ("W&B paint: run r2 crashed", ["ji/paint", "ji/paint/r2"]))
        self.assertEqual(r3.data["url"], ("https://wandb.ai/ji/paint/runs/r3"))
        self.assertEqual(source.take(seen), [])
        self.assertEqual(bodies[1]["variables"], {"entity": "ji", "project": "paint"})

    def test_no_key_is_missing(self):
        def key():
            raise feed.WatchError("watch.missing", "Weights & Biases is not signed in")

        with self.assertRaises(feed.WatchError) as caught:
            WandB(get=None, key=key).take({})
        self.assertEqual(caught.exception.code, "watch.missing")

    def test_a_failing_project_keeps_the_others_runs(self):
        projects = {"data": {"models": {"edges": [{"node": {"name": "paint"}}, {"node": {"name": "hidden"}}]}}}
        answers = {"paint": [runs(("r1", "running")), runs(("r1", "failed")), runs(("r1", "failed"))],
                   "hidden": [runs(), {"errors": ["permission denied"]}, runs()]}
        asked = []

        def get(url, headers, body=None):
            if "viewer" in body["query"]:
                asked.append("viewer")
                return {"data": {"viewer": {"entity": "ji"}}}
            if "models" in body["query"]:
                return projects
            return answers[body["variables"]["project"]].pop(0)

        source, seen = WandB(get=get, key=lambda: "k"), {}
        self.assertEqual(source.take(seen), [])
        [r1] = source.take(seen)
        self.assertEqual(r1.text, "W&B paint: run r1 failed")
        self.assertIn("1 of 2 projects failed: hidden:", source.problem)
        self.assertEqual(source.take(seen), [], "the run told while another project failed is not told again")
        self.assertIsNone(source.problem)
        self.assertEqual(asked, ["viewer"], "the key's entity is asked once")

    def test_runs_still_shown_are_never_forgotten(self):
        projects = {"data": {"models": {"edges": [{"node": {"name": f"p{i}"}} for i in range(3)]}}}
        window = runs(*[(f"r{i}", "finished") for i in range(20)])

        def get(url, headers, body=None):
            return projects if "models" in body["query"] else window

        source, seen = WandB(entity="ji", get=get, key=lambda: "k"), {}
        seen["runs"] = {f"ji/p0/old{i}": "finished" for i in range(3000)}
        source.take(seen)
        self.assertEqual(len(seen["runs"]), 60, "runs that left a project's window are dropped")
        self.assertEqual(source.take(seen), [], "nothing still shown is told again")

    def test_wandb_login_on_windows_writes_underscore_netrc(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "_netrc").write_text("machine api.wandb.ai\n  login user\n  password k3y\n")
            with patch.dict("os.environ", {"HOME": home, "USERPROFILE": home}, clear=False), \
                    patch("harness_watch.wandb.Path.home", return_value=Path(home)):
                os.environ.pop("WANDB_API_KEY", None)
                self.assertEqual(wandb_key(), "k3y")


class FakeSource:
    namespace, event, poll = "fake", "fake.thing", 0.05
    event_line = item_line = login_text = "fake"

    def __init__(self):
        self.next, self.error, self.problem = [], None, None

    def take(self, seen):
        if self.error:
            raise self.error
        seen["n"] = seen.get("n", 0) + 1
        items, self.next = self.next, []
        return items


class SpaceTest(unittest.TestCase):
    def test_items_arrive_as_events(self):
        async def go():
            with tempfile.TemporaryDirectory() as folder:
                config = Path(folder) / "fake.json"
                config.write_text(json.dumps({"identity": "default"}))
                source = FakeSource()
                space = feed.WatchSpace(source, settings=feed.Settings(config))
                listening = asyncio.Event()
                address = {}

                def ready(found):
                    address["at"] = found
                    listening.set()

                task = asyncio.get_running_loop().create_task(space.serve("ws://127.0.0.1:0", ready))
                await asyncio.wait_for(listening.wait(), 10)
                agent = await Participant.connect(address["at"], key=generate_key())
                await agent.join("member")
                events = []
                agent.on("event", events.append)
                await agent.subscribe()

                async def until(ready):
                    for _ in range(500):
                        if ready():
                            return
                        await asyncio.sleep(0.02)
                    raise AssertionError("it did not happen")

                def of(kind):
                    return [e["data"] for e in events if e["type"] == kind]

                await until(lambda: space.online)
                source.next = [feed.Item("a", one := [{"kind": "x", "id": "one", "name": "one"}], "A failed"), feed.Item("b", one, "B finished", {"state": "finished"})]
                await until(lambda: len(of("fake.thing")) == 2)
                failed, finished = of("fake.thing")
                self.assertEqual((failed["text"], finished["in"], finished["state"]), ("A failed", one, "finished"))
                self.assertTrue(failed["message"].startswith("msg:fake-"))
                self.assertGreater(json.loads(config.read_text())["seen"]["n"], 0)
                self.assertEqual(json.loads(config.read_text())["identity"], "default")
                source.problem = "1 of 2 projects failed: gone"
                await until(lambda: of("fake.online") and of("fake.online")[-1].get("reason"))
                self.assertEqual(of("fake.online")[-1], {"online": True, "reason": "1 of 2 projects failed: gone"})
                source.error = feed.WatchError("watch.missing", "not signed in")
                await until(lambda: of("fake.online") and of("fake.online")[-1]["online"] is False)
                self.assertIn("not signed in", of("fake.online")[-1]["reason"])
                self.assertIs(of("fake.online")[-1]["login"], False)
                await agent.close()
                await space.space.close()
                await asyncio.wait_for(task, 10)

        asyncio.run(go())

def notification(id):
    return {"discussionEventId": id, "type": "repo", "repo": {"name": "me/m", "type": "model"}, "discussion": {"num": 1, "title": id}}


class RecordTest(unittest.TestCase):
    """What a poll that failed and a restart leave of what is told."""

    def space(self, folder, answers):
        source = HuggingFace(get=lambda url, headers, body=None: answers.pop(0), token=lambda: "t0k")
        space = feed.WatchSpace(source, settings=feed.Settings(Path(folder) / "huggingface.json"), data=Path(folder))
        return space

    def shown(self, space):
        things = space._observe(SimpleNamespace(forms=[]))["structure"]["things"]
        return [thing["title"] for thing in things if thing["type"] == "huggingface.item"]

    def test_a_poll_that_fails_part_way_marks_nothing_as_told(self):
        a, b, c = (notification(id) for id in "ABC")

        async def go(folder):
            space = self.space(folder, [{"notifications": []}, {"notifications": [None, b, a]}, {"notifications": [c, b, a]}])
            polls = [await space.poll_once() for _ in range(3)]
            shown, kept = self.shown(space), json.loads((Path(folder) / "huggingface.json").read_text())["seen"]["events"]
            await space.space.close()
            return polls, shown, kept

        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(asyncio.run(go(folder)), ([True, False, True], ["A", "B", "C"], ["A", "B", "C"]))

    def test_what_was_told_is_recent_after_a_restart_and_not_told_again(self):
        a, b = notification("A"), notification("B")

        async def go(folder, answers):
            space = self.space(folder, answers)
            before = self.shown(space)
            for _ in list(answers):
                self.assertTrue(await space.poll_once())
            told = [event["data"]["title"] for event in space.space.store.read() if event["type"] == "huggingface.notification"]
            shown = self.shown(space)
            await space.space.close()
            return before, shown, told

        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(asyncio.run(go(folder, [{"notifications": []}, {"notifications": [a]}])), ([], ["A"], ["A"]))
            self.assertEqual(asyncio.run(go(folder, [{"notifications": [a]}, {"notifications": [b, a]}])), (["A"], ["A", "B"], ["A", "B"]))


class EntryTest(unittest.TestCase):
    def refused(self, main, argv):
        said = io.StringIO()
        with self.assertRaises(SystemExit) as ended, contextlib.redirect_stderr(said):
            main(argv)
        self.assertEqual(ended.exception.code, 2)
        return said.getvalue()

    def test_a_project_that_is_none_is_said_as_usage(self):
        said = self.refused(overleaf_main, ["--projects", "oops"])
        self.assertIn("error: not an Overleaf project id or link: 'oops'", said)
        self.assertNotIn("Traceback", said)

    def test_a_damaged_account_file_is_named(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "account.json"
            for text in ('{"seen":', "[]"):
                config.write_text(text)
                for main in (huggingface_main, wandb_main, overleaf_main):
                    with self.subTest(text=text, main=main.__module__):
                        said = self.refused(main, ["--config", str(config)])
                        self.assertIn(f"error: the account's file {config} cannot be read", said)


class DeclarationTest(unittest.TestCase):
    def test_each_space_names_its_entry(self):
        sources = {"overleaf": Overleaf, "huggingface": HuggingFace, "wandb": WandB}
        for name, source in sources.items():
            space = tomllib.loads((PACKAGE / "spaces" / f"{name}.toml").read_text(encoding="utf-8"))
            self.assertEqual(space["entry"], f"harness_watch.{name}:main")
            self.assertEqual(space["channel"]["notifications"]["event"], source.event)
            self.assertEqual(space["channel"]["login"]["online"], f"{name}.online")


if __name__ == "__main__":
    unittest.main()
