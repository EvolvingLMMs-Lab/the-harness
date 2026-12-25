"""The calendar as it is shown and used: an entry that was asked for in a chat wakes the agent when due (a missed one once, for its
latest time), what happened is shown with the entries (who began each turn, the outcome, refusals, asleep), and the summary."""
import os
import tempfile
import time
from datetime import datetime, timedelta
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from test_agent_life import NoTasks, Recorder, wait_for


class CalendarTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def life(self, chat, clock=None):
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        life = Life(Identity("default"), model=lambda: chat, tasks=lambda row: NoTasks(), clock=clock or time.time)
        life.start()
        return life

    def test_remind_me_every_day_and_a_missed_one_is_taken_up_once(self):
        now = [datetime(2026, 12, 5, 8, 0).timestamp()]
        reminder = "Time for the stand-up notes."
        owner_chat = Recorder([
            "<python>\nlife.world(op='call', path='/App/calendar', program='create', "
            "arguments={'text': 'stand-up notes', 'time': '2026-12-05T09:00', 'repeat': 'daily', 'kind': 'reminder'})\n</python>",
            "I'll remind you every day at 9.",
        ])
        life = self.life(owner_chat, lambda: now[0])

        def model_for_turn():
            job = life.current["main"]
            if job.kind == "owner":
                return owner_chat
            if job.data.get("entry"):
                return Recorder([f"<python>\nlife.send({reminder!r})\n</python>", "<done>sent</done>"])
            return Recorder(["<done>quiet</done>"])

        life.model_factory = model_for_turn
        try:
            life.say("main", "remind me every day at 9 am to write the stand-up notes", wait=True)
            entry, = life.calendar.rows()
            self.assertEqual((entry["by"], entry["repeat"]), ("agent", "daily"))
            latest = datetime(2026, 12, 8, 9, 0).timestamp()
            resume = latest + 60

            def came_of():
                return next(row.get("completed_at") for row in life.calendar.week()["entries"] if row["id"] == entry["id"] and row["start"] == latest)

            with mock.patch.object(life, "wake", wraps=life.wake) as wake:
                now[0] = resume
                # The loop sleeps until its next due instant; a jumped test clock has to say so.
                life.inbox.put(("tick",))
                wait_for(came_of)
                self.assertEqual(life.calendar.find(entry["id"])["done"], latest)
                # Look again for the same time, including dispatches coalesced in the queue.
                life.inbox.put(("tick",))
                wait_for(life.inbox.empty)
                self.assertEqual(sum(c.kwargs.get("entry") == entry["id"] for c in wake.call_args_list), 1)
            rows = life.chats.read("main")
            self.assertEqual(sum(r["why"].count("on the calendar: stand-up notes")
                                 for r in rows if r["event"] == "woken"), 1)
            self.assertEqual([r["text"] for r in rows if r["event"] == "reply"].count(reminder), 1)
        finally:
            life.close()

    def test_default_week_ends_at_local_midnight_across_clock_changes(self):
        from types import SimpleNamespace

        from harness_agent.runtime.life_calendar import LifeCalendar

        if not hasattr(time, "tzset"):
            self.skipTest("requires time.tzset")
        self.addCleanup(time.tzset)
        with mock.patch.dict(os.environ, {"TZ": "EST5EDT,M3.2.0,M11.1.0"}):
            time.tzset()
            for monday in (datetime(2026, 3, 2), datetime(2026, 10, 26)):
                with self.subTest(monday=monday):
                    following = monday + timedelta(days=7)
                    rows = [{"id": title, "title": title, "at": at.timestamp(), "until": None, "kind": "task", "repeat": None, "by": "owner",
                             "chat": "main", "note": "", "done": None}
                            for title, at in (("Sunday", following - timedelta(minutes=30)), ("Monday", following))]
                    life = SimpleNamespace(activity=SimpleNamespace(shown=lambda *a: []), clock=monday.timestamp, paused_own=False,
                                           _world_onward=None)
                    calendar = LifeCalendar(life)
                    calendar._rows = rows
                    week = calendar.week()
                    self.assertEqual(week["start"], monday.timestamp())
                    self.assertEqual(week["end"], following.timestamp())
                    self.assertEqual([row["title"] for row in week["entries"]], ["Sunday"])
                    before = calendar.slot_snapshot((following - timedelta(minutes=45)).timestamp())
                    self.assertEqual(before["upcoming_blocks_today"], 1)
                    self.assertEqual(before["free_slot_minutes"], 15)
                    after = calendar.slot_snapshot((following - timedelta(minutes=15)).timestamp())
                    self.assertEqual(after["upcoming_blocks_today"], 0)
                    self.assertEqual(after["free_slot_minutes"], 15)

    def test_the_week_shows_who_did_what_and_its_outcome(self):
        chat = Recorder(["hello"])
        life = self.life(chat)
        life.say("main", "hi", wait=True)
        life.activity.log(kind="asleep", title="asleep", start=time.time() - 7200, end=time.time() - 3600, who="tree")
        week = life.calendar.week()
        kinds = {(e["kind"], e["who"]) for e in week["entries"]}
        self.assertIn(("turn", "owner"), kinds)
        self.assertIn(("asleep", "tree"), kinds)
        turn = next(e for e in week["entries"] if e["kind"] == "turn")
        self.assertEqual(turn["outcome"], "done")
        life.close()

    def test_on_demand_summary_writes_main_and_dreams(self):
        now = [datetime.now().replace(hour=14, minute=30).timestamp()]
        life = self.life(Recorder([]), lambda: now[0])
        life.activity.state.update(summarized=now[0] - 86400)
        life.activity.log(kind="turn", who="own", title="fixed the failing test", start=now[0] - 3600,
                          end=now[0] - 3000, outcome="done")
        # No hardcoded wall-clock cron fires automatically; summary is generated on demand (or by a skill of the tree)
        res = life.activity.record_summary(now[0])
        self.assertIn("fixed the failing test (done)", res["text"])
        self.assertIn("Waiting for your approval: nothing", res["text"])
        summaries = [r for r in life.chats.read("main") if r["event"] == "summary"]
        self.assertEqual(len(summaries), 1)
        self.assertIn("fixed the failing test (done)", summaries[0]["text"])
        self.assertTrue((life.identity.directory / "DREAMS.md").exists())
        life.close()

    def test_behavior_tree_reactions_are_excluded_from_calendar_week(self):
        now = [datetime(2026, 12, 1, 10, 0).timestamp()]
        life = self.life(Recorder([]), lambda: now[0])
        # Historical reaction entries in calendar-log.jsonl are filtered out, while asleep remains.
        life.activity.log(kind="reaction", title="periodic check", who="tree", start=now[0] - 600, end=now[0] - 590)
        life.activity.log(kind="asleep", title="asleep", who="tree", start=now[0] - 3600, end=now[0] - 1800)
        # New BT _answer firings no longer write reaction entries into calendar-log.jsonl.
        life._answer("main", {"node": "demo", "about": "silent trigger", "path": ["root", "demo"], "answer": {}})
        week = life.calendar.week(now[0] - 7200, now[0] + 3600)
        self.assertFalse(any(e["kind"] == "reaction" for e in week["entries"]))
        self.assertTrue(any(e["kind"] == "asleep" for e in week["entries"]))
        life.close()

    def test_silent_noop_autonomous_turn_is_not_logged_to_calendar(self):
        from types import SimpleNamespace

        now = [datetime(2026, 12, 1, 10, 0).timestamp()]
        life = self.life(Recorder([]), lambda: now[0])
        started = now[0] - 10
        life.chats.record("main", "done", note="nothing needs attention")
        job_silent = SimpleNamespace(kind="wake", data={"why": ["periodic check"]})
        life._logged("main", job_silent, started, {})
        week = life.calendar.week(now[0] - 3600, now[0] + 3600)
        self.assertEqual([e for e in week["entries"] if e["kind"] == "turn"], [])

        # An autonomous turn that actually replied IS logged.
        started2 = now[0] + 10
        now[0] = started2
        life.chats.record("main", "reply", text="Found a regression in tests")
        job_replied = SimpleNamespace(kind="wake", data={"why": ["check CI"]})
        now[0] += 5
        life._logged("main", job_replied, started2, {"answer": "Found a regression in tests"})
        week2 = life.calendar.week(now[0] - 3600, now[0] + 3600)
        turns = [e for e in week2["entries"] if e["kind"] == "turn"]
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]["title"], "check CI")
        life.close()

    def test_live_and_completed_paused_bands_appear_in_week(self):
        now = [datetime(2026, 12, 1, 10, 0).timestamp()]
        life = self.life(Recorder([]), lambda: now[0])
        life.pause_own(True)
        week_live = life.calendar.week(now[0] - 3600, now[0] + 3600)
        live_paused = [e for e in week_live["entries"] if e["kind"] == "paused" and e.get("live")]
        self.assertEqual(len(live_paused), 1)
        self.assertEqual(live_paused[0]["title"], "autonomous paused")

        now[0] += 1800
        life.pause_own(False)
        week_done = life.calendar.week(now[0] - 3600, now[0] + 3600)
        self.assertFalse(any(e.get("live") for e in week_done["entries"]))
        completed = [e for e in week_done["entries"] if e["kind"] == "paused"]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["end"] - completed[0]["start"], 1800)

        life.close()

    def test_week_projects_live_running_turn_until_it_finishes(self):
        import threading
        from harness_agent.runtime.life import Job

        now = [datetime(2026, 12, 2, 0, 1, 0).timestamp()]
        entered = threading.Event()
        release = threading.Event()

        class BlockingChat(Recorder):
            def complete(self, system, messages, **options):
                entered.set()
                release.wait(5)
                return super().complete(system, messages, **options)

        # A plain-text wrap-up is private and would leave no completed calendar entry.
        chat = BlockingChat([
            '<python>\nlife.send(text="Finished the folder check.")\n</python>',
            "finished autonomous run",
        ])
        life = self.life(chat, lambda: now[0])
        try:
            chat_id = "place-sihan-machine"
            life.chats.ensure(chat_id, kind="place", title="sihan-machine", place="sihan-machine")
            job = Job("wake", chat_id, why=["folder.changed in sihan-machine"], whose="own", paced=False)
            life._submit(job)
            self.assertTrue(entered.wait(5), "autonomous turn did not start")

            # Advance clock while the turn is still running: it must appear live on the calendar.
            now[0] += 180
            week = life.calendar.week()
            live_entries = [e for e in week["entries"] if e.get("live")]
            self.assertEqual(len(live_entries), 1)
            live = live_entries[0]
            self.assertEqual(live["id"], f"live-{job.id}")
            self.assertEqual(live["who"], "own")
            self.assertEqual(live["by"], "agent")
            self.assertEqual(live["kind"], "turn")
            self.assertEqual(live["outcome"], "pending")
            self.assertEqual(live["chat"], chat_id)
            self.assertEqual(live["place"], "sihan-machine")
            self.assertIn("folder.changed in sihan-machine", live["title"])
            self.assertGreater(live["end"], live["start"])

            # Search also finds the live running entry.
            searched = life.calendar.week(q="sihan-machine")
            self.assertTrue(any(e["id"] == f"live-{job.id}" for e in searched["entries"]))

            # Release the turn: once finished, the live entry is replaced by the completed log entry.
            release.set()
            wait_for(lambda: job.done.is_set())
            replies = [row["text"] for row in life.chats.read(chat_id) if row["event"] == "reply"]
            self.assertEqual(replies, ["Finished the folder check."])
            after = life.calendar.week()
            self.assertFalse(any(e.get("live") for e in after["entries"]))
            completed = [e for e in after["entries"] if e["kind"] == "turn" and e["chat"] == chat_id]
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0]["outcome"], "done")
            self.assertTrue(str(completed[0]["id"]).startswith("log-"))
        finally:
            release.set()
            life.close()

    def test_week_excludes_compact_and_review_only_live_jobs(self):
        from harness_agent.runtime.life import Job

        now = [datetime(2026, 12, 2, 0, 5, 0).timestamp()]
        life = self.life(Recorder([]), lambda: now[0])
        try:
            compact = Job("compact", "main")
            compact.started = now[0] - 30
            review = Job("wake", "review-chat", why=["quiet_review"], review_only=True)
            review.started = now[0] - 20
            with life._ready:
                life.current["main"] = compact
                life.current["review-chat"] = review
                life.busy.update({"main", "review-chat"})
            week = life.calendar.week()
            self.assertFalse(any(e.get("live") for e in week["entries"]))
        finally:
            with life._ready:
                life.current.clear()
                life.busy.clear()
            life.close()
