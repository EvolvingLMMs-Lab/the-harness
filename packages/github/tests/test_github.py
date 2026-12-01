"""The GitHub space against a fake gh: what arrives, what wakes, and one outcome for each act."""

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from agent_space import End, Participant, generate_key

from harness_github import space as github


class FakeGh:
    """GitHub's notifications API as `gh api` gives it."""

    def __init__(self):
        self.rows, self.calls, self.comments, self.read = [], [], [], []
        self.failing = None
        self.poll = "60"

    def notify(self, number, *, reason="review_requested", kind="PullRequest", title="Fix the parser",
               updated="2026-12-01T10:00:00Z", repo="acme/app"):
        api = f"https://api.github.com/repos/{repo}/{'pulls' if kind == 'PullRequest' else 'issues'}/{number}"
        self.rows = [r for r in self.rows if r["id"] != str(number)] + [{
            "id": str(number), "reason": reason, "unread": True, "updated_at": updated,
            "subject": {"title": title, "type": kind, "url": api if kind in ("PullRequest", "Issue") else None,
                        "latest_comment_url": f"https://api.github.com/repos/{repo}/issues/comments/{number}9"},
            "repository": {"full_name": repo, "html_url": f"https://github.com/{repo}"}}]

    def __call__(self, args, body=None):
        self.calls.append((list(args), body))
        if self.failing:
            raise github.GhError(*self.failing)
        first = args[0]
        if first == "user":
            return {}, {"login": "octo"}
        if first.startswith("notifications?"):
            since = first.split("since=")[1].split("&")[0]
            assert ("participating=true" in first) is True
            return {"x-poll-interval": self.poll}, [r for r in self.rows if r["updated_at"] >= since]
        if first == "-X" and args[1] == "PATCH":
            self.read.append(args[2])
            return {}, None
        if first == "-X" and args[1] == "POST":
            self.comments.append((args[2], body))
            return {}, {"html_url": "https://github.com/acme/app/pull/7#issuecomment-1"}
        if "/comments/" in first:
            return {}, {"user": {"login": "rev"}, "body": "Please also update the docs."}
        if "/pulls/" in first or "/issues/" in first:
            return {}, {"state": "open", "draft": False, "user": {"login": "dev"}, "body": "Fixes #3."}
        raise AssertionError(args)


class World:
    def __init__(self, wake="involved"):
        self.wake = wake

    async def __aenter__(self):
        self.folder = tempfile.TemporaryDirectory()
        self.config = Path(self.folder.name) / "github.json"
        self.config.write_text(json.dumps({"identity": "default"}))
        self.gh = FakeGh()
        self.gh.notify(1, title="old", updated="2026-11-01T00:00:00Z")      # before it connects: never an event
        clock = lambda: datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)  # noqa: E731
        self.space = github.GitHubSpace(settings=github.Settings(self.config), wake=self.wake, poll=0.05,
                                        gh=self.gh, clock=clock)
        self.listening = asyncio.Event()
        self.task = asyncio.get_running_loop().create_task(self.space.serve("ws://127.0.0.1:0", self._ready))
        await asyncio.wait_for(self.listening.wait(), 10)
        self.agent = await Participant.connect(self.address, key=generate_key())
        await self.agent.join("member")
        self.events = []
        self.agent.on("event", self.events.append)
        await self.agent.subscribe()
        await self.until(lambda: self.space.online and self.space.settings.since)
        self.gh.poll = "0"
        return self

    def _ready(self, address):
        self.address = address
        self.listening.set()

    async def until(self, ready, seconds=10.0):
        for _ in range(int(seconds / 0.02)):
            if ready():
                return True
            await asyncio.sleep(0.02)
        raise AssertionError("it did not happen")

    def notifications(self):
        return [e for e in self.events if e["type"] == "github.notification"]

    async def arrived(self, count=1):
        await self.until(lambda: len(self.notifications()) >= count)
        return self.notifications()[count - 1]

    async def __aexit__(self, *exc):
        await self.agent.close()
        await self.space.space.close()
        await asyncio.wait_for(self.task, 10)
        self.folder.cleanup()


def run(coro):
    return asyncio.run(coro)


class Arriving(unittest.TestCase):
    def test_only_threads_changed_after_it_connected_arrive_once_each(self):
        async def go():
            async with World() as w:
                w.gh.notify(7, updated="2026-12-01T10:00:00Z")
                event = await w.arrived()
                data = event["data"]
                self.assertEqual((data["repo"], data["kind"], data["reason"], data["title"]),
                                 ("acme/app", "PullRequest", "review_requested", "Fix the parser"))
                self.assertEqual((data["chat"], data["url"]), ("repo:acme/app", "https://github.com/acme/app/pull/7"))
                self.assertEqual(event["source"], "outside")
                await asyncio.sleep(0.2)
                self.assertEqual(len(w.notifications()), 1, "the same update is told once")
                w.gh.notify(7, reason="mention", updated="2026-12-01T11:00:00Z")
                self.assertEqual((await w.arrived(2))["data"]["reason"], "mention")
                self.assertEqual(json.loads(w.config.read_text())["since"], "2026-12-01T11:00:00Z")
        run(go())

    def test_what_asks_the_owner_wakes_it_and_the_rest_is_recorded(self):
        async def go():
            async with World() as w:
                w.gh.notify(8, reason="subscribed", kind="Issue", updated="2026-12-01T10:00:00Z")
                w.gh.notify(9, reason="ci_activity", kind="CheckSuite", updated="2026-12-01T10:01:00Z")
                first, second = await w.arrived(1), await w.arrived(2)
                self.assertEqual([first["data"]["addressed"], second["data"]["addressed"]], [False, True])
            for wake, addressed in (("all", True), ("off", False)):
                async with World(wake=wake) as w:
                    w.gh.notify(8, reason="subscribed", kind="Issue", updated="2026-12-01T10:00:00Z")
                    self.assertEqual((await w.arrived())["data"]["addressed"], addressed, wake)
        run(go())

    def test_gh_signed_out_says_so_and_it_comes_back(self):
        async def go():
            async with World() as w:
                w.gh.failing = ("gh.failed", "gh: Requires authentication (HTTP 401)")
                await w.until(lambda: not w.space.online)
                self.assertIn("gh auth login", w.space.reason)
                w.gh.failing = None
                w.gh.notify(7, updated="2026-12-01T10:00:00Z")
                await w.arrived()
                self.assertTrue(w.space.online)
        run(go())


class Acting(unittest.TestCase):
    def test_read_mark_read_and_comment(self):
        async def go():
            async with World() as w:
                w.gh.notify(7, updated="2026-12-01T10:00:00Z")
                message = (await w.arrived())["data"]["message"]
                out = await w.agent.act("github.read", message)
                self.assertIs(out.end, End.DONE)
                self.assertEqual((out.result["state"], out.result["author"], out.result["body"]), ("open", "dev", "Fixes #3."))
                self.assertEqual(out.result["latest_comment"], {"author": "rev", "body": "Please also update the docs."})
                self.assertIs((await w.agent.act("github.mark_read", message)).end, End.DONE)
                self.assertEqual(w.gh.read, ["notifications/threads/7"])
                out = await w.agent.act("github.comment", message, {"text": "Updated the docs."})
                self.assertIs(out.end, End.DONE)
                self.assertEqual(w.gh.comments, [("repos/acme/app/issues/7/comments", {"body": "Updated the docs."})])
                await w.until(lambda: any(e["type"] == "github.commented" for e in w.events))
                own = next(e for e in w.events if e["type"] == "github.commented")
                self.assertTrue(own["source"].startswith("presence/"))
        run(go())

    def test_each_failure_is_one_outcome(self):
        async def go():
            async with World() as w:
                w.gh.notify(9, reason="ci_activity", kind="CheckSuite", updated="2026-12-01T10:00:00Z")
                check = (await w.arrived())["data"]["message"]
                out = await w.agent.act("github.comment", check, {"text": "?"})
                self.assertEqual((out.end, out.reason.code), (End.REFUSED, "github.not_commentable"))
                out = await w.agent.act("github.read", "gh:404:x")
                self.assertEqual((out.end, out.reason.code), (End.REFUSED, "github.unknown_thread"))
                w.gh.notify(7, updated="2026-12-01T10:05:00Z")
                pull = (await w.arrived(2))["data"]["message"]
                w.gh.failing = ("gh.timeout", "gh did not answer within 30 s")
                out = await w.agent.act("github.comment", pull, {"text": "x"})
                self.assertEqual((out.end, out.reason.code), (End.UNKNOWN, "gh.timeout"))
                self.assertEqual(out.unconfirmed, ["posted"])
                w.gh.failing = ("gh.failed", "gh: Resource not accessible by integration (HTTP 403)")
                out = await w.agent.act("github.comment", pull, {"text": "x"})
                self.assertEqual((out.end, out.reason.code), (End.FAILED, "gh.failed"))
        run(go())


class Pages(unittest.TestCase):
    def test_api_addresses_become_pages(self):
        self.assertEqual(github.html_url("https://api.github.com/repos/a/b/pulls/3", "https://github.com/a/b"),
                         "https://github.com/a/b/pull/3")
        self.assertEqual(github.html_url("https://api.github.com/repos/a/b/issues/4", "https://github.com/a/b"),
                         "https://github.com/a/b/issues/4")
        self.assertEqual(github.html_url(None, "https://github.com/a/b"), "https://github.com/a/b")


if __name__ == "__main__":
    unittest.main()
