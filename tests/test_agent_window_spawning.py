"""Contract and regression tests for agent-spawned visible windows & sub-windows (`life__chat`),
recursive `parent_chat` scope hierarchy, context forking, auto-worktree isolation, batch
completion wakeup (`on_all_done`), and L4 safety guardrails.
"""
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase, mock

import helpers  # noqa: F401
from test_agent_life import NoTasks, Recorder


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def _init_git_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@harness.local"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Harness Test"], cwd=str(path), check=True, capture_output=True)
    (path / "README.md").write_text("# demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(path), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(path), check=True, capture_output=True)


class _BlockingModel(Recorder):
    """Thread-safe scripted chat model that optionally blocks when a message matches `block_on`."""

    def __init__(
        self,
        replies,
        *,
        gate: threading.Event | None = None,
        block_on: str | None = None,
        entered: threading.Event | None = None,
        cancellable: bool = False,
    ):
        super().__init__(replies)
        self.gate = gate
        self.block_on = block_on
        self.entered = entered
        self.cancellable = cancellable

    def complete(self, system, messages, **options):
        cancellation = options.get("cancellation")
        blob = " ".join(str(m.get("content") or "") for m in (messages or ()) if isinstance(m, dict))
        should_block = self.gate is not None and (self.block_on is None or self.block_on in blob)
        if should_block:
            if self.entered is not None:
                self.entered.set()
            if self.cancellable and cancellation is not None:
                deadline = time.monotonic() + 5.0
                while not self.gate.is_set() and time.monotonic() < deadline:
                    cancellation.check()
                    cancellation.event.wait(timeout=0.02)
                cancellation.check()
            else:
                self.gate.wait(timeout=5.0)
        return super().complete(system, messages, **options)


class AgentWindowSpawningTests(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": self._tmp.name, "HARNESS_DATA": self._tmp.name})
        self._env.start()
        self._lives = []
        self.repo = Path(self._tmp.name) / "repo_a"
        _init_git_repo(self.repo)
        self.plain = Path(self._tmp.name) / "plain_b"
        self.plain.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        for life in reversed(self._lives):
            try:
                life.close()
            except Exception:
                pass
            try:
                life.chats.close()
            except Exception:
                pass
        self._env.stop()
        self._tmp.cleanup()

    def _make_life(self, *, model_factory=None, clock=None, start=False):
        from harness_agent.runtime.life import Life
        from harness_agent.places.places import FolderPlace
        from harness_agent.memory.state import Identity

        life = Life(
            Identity("default"),
            model=model_factory or (lambda: Recorder(["ok"])),
            tasks=lambda row: NoTasks(),
            clock=clock or time.time,
        )
        self._lives.append(life)
        life.places["repo_a"] = FolderPlace(
            {"id": "repo_a", "kind": "folder", "title": "Repo A", "folder": str(self.repo), "proactive": "do"},
            lambda *_: None,
        )
        life.places["plain_b"] = FolderPlace(
            {"id": "plain_b", "kind": "folder", "title": "Plain B", "folder": str(self.plain), "proactive": "learn"},
            lambda *_: None,
        )
        life.places["muted_c"] = FolderPlace(
            {"id": "muted_c", "kind": "folder", "title": "Muted C", "folder": str(self.plain), "proactive": "off"},
            lambda *_: None,
        )
        life.chats.ensure("place-repo_a", kind="place", title="Repo A", place="repo_a")
        life.chats.ensure("place-plain_b", kind="place", title="Plain B", place="plain_b")
        if start:
            life.start()
        return life

    def test_scope_hierarchy_nested_subwindow_and_note_parent(self):
        from harness_agent.runtime.scope import can_read_scope, nesting_depth, parent_scope_chat

        life = self._make_life()
        u1 = life.chats.new("User thread", title_source="user")
        life.chats.update(u1, place="repo_a")
        sub = life.chats.new("Sub check", title_source="auto", parent_chat=u1, created_by="agent")
        life.chats.update(sub, place="repo_a")

        s_main = life.scope("main")
        s_place = life.scope("place-repo_a")
        s_u1 = life.scope(u1)
        s_sub = life.scope(sub)

        self.assertEqual(s_u1.path, ("identity", "place:repo_a", f"thread:{u1}"))
        self.assertEqual(s_sub.path, ("identity", "place:repo_a", f"thread:{u1}", f"thread:{sub}"))
        self.assertEqual(nesting_depth("main", life.chats.meta), 0)
        self.assertEqual(nesting_depth(u1, life.chats.meta), 0)
        self.assertEqual(nesting_depth(sub, life.chats.meta), 1)

        # Downward visibility holds along the nested path; upward is denied.
        self.assertTrue(can_read_scope(s_main, s_sub))
        self.assertTrue(can_read_scope(s_place, s_sub))
        self.assertTrue(can_read_scope(s_u1, s_sub))
        self.assertFalse(can_read_scope(s_sub, s_u1))
        self.assertFalse(can_read_scope(s_sub, s_place))

        # Direct parent resolution targets u1, and note_parent posts into u1 (not place-repo_a).
        self.assertEqual(parent_scope_chat(s_sub, life.chats.find), u1)
        life.levels[sub] = "owner"
        res = life.note_parent(sub, {"text": "found root cause"})
        self.assertTrue(res.get("posted"))
        self.assertEqual(res.get("parent"), u1)
        parent_replies = [r for r in life.chats.read(u1) if r.get("event") == "reply"]
        self.assertTrue(any("found root cause" in str(r.get("text") or "") for r in parent_replies))

        # Deleting parent reparents orphaned child cleanly to None.
        life.chats.delete(u1)
        self.assertIsNone(life.chats.meta(sub).get("parent_chat"))

    def test_open_sub_window_auto_worktree_and_delegated_completion_wakes_parent(self):
        woken = []
        life = self._make_life(model_factory=lambda: _BlockingModel(["Child finished analysis."]))
        orig_wake = life.wake
        life.wake = lambda chat, why, **kw: woken.append((chat, why, kw))
        life.levels["place-repo_a"] = "owner"

        res = life.chat_action("place-repo_a", {
            "op": "open",
            "relation": "sub",
            "title": "Isolate bug fix",
            "prompt": "Check README and report back.",
        })
        self.assertTrue(res.get("ok"), res)
        child_id = res["chat"]
        self.assertEqual(res["parent_chat"], "place-repo_a")
        self.assertEqual(res["place"], "repo_a")
        # Git folder with same bound place + writable mode -> auto-selects worktree!
        self.assertEqual(res["isolation"], "worktree")
        self.assertTrue(res.get("branch"))
        self.assertEqual(res["notify_parent"], "on_all_done")

        # Parent recorded an inline opened card.
        opened_cards = [r for r in life.chats.read("place-repo_a") if r.get("event") == "child_chat" and r.get("state") == "opened"]
        self.assertEqual(len(opened_cards), 1)
        self.assertEqual(opened_cards[0]["child"], child_id)

        # Wait for the child worker to finish the delegated turn.
        self.assertTrue(_wait_until(lambda: len(woken) >= 1, timeout=6.0), "parent should wake on child completion")
        self.assertEqual(woken[0][0], "place-repo_a")
        triggers = woken[0][2].get("trigger_events") or []
        self.assertEqual(triggers[0]["kind"], "chat.child_done")
        self.assertEqual(triggers[0]["data"]["child"], child_id)
        self.assertEqual(triggers[0]["data"]["status"], "done")
        self.assertIn("Child finished analysis.", triggers[0]["data"]["summary"])

        # Child transcript has visible delegated prompt (from_owner=False) and reply; owner_joined remains False.
        read_res = life.chat_action("place-repo_a", {"op": "read", "chat": child_id})
        self.assertFalse(read_res["owner_joined"])
        self.assertTrue(any(m["event"] == "user" and m["from_owner"] is False for m in read_res["messages"]))
        self.assertTrue(any(m["event"] == "reply" and "Child finished analysis." in m["text"] for m in read_res["messages"]))

        # Listing exposes hierarchy fields SSOT.
        listed = {row["chat"]: row for row in life.chats.listing()}
        self.assertEqual(listed[child_id]["parent_chat"], "place-repo_a")
        self.assertEqual(listed[child_id]["created_by"], "agent")
        self.assertEqual(listed["place-repo_a"]["children_count"], 1)

        # Clean up worktree before tearDown.
        life.wake = orig_wake

    def test_plan_mode_auto_isolation_skips_worktree(self):
        life = self._make_life()
        life.levels["place-repo_a"] = "owner"
        res = life.chat_action("place-repo_a", {
            "op": "open",
            "relation": "sub",
            "title": "Read-only audit",
            "mode": "plan",
            "isolation": "auto",
        })
        self.assertTrue(res.get("ok"), res)
        self.assertIsNone(res.get("isolation"))
        self.assertEqual(res.get("mode"), "plan")

    def test_batch_on_all_done_waits_for_all_siblings_then_wakes_once(self):
        gate_b = threading.Event()
        life = self._make_life(
            model_factory=lambda: _BlockingModel(["Batch worker done"], gate=gate_b, block_on="Task 2")
        )
        woken = []
        life.wake = lambda chat, why, **kw: woken.append((chat, why, kw))
        life.levels["main"] = "owner"

        r1 = life.chat_action("main", {
            "op": "open",
            "relation": "sub",
            "title": "Worker 1",
            "prompt": "Task 1",
            "batch_id": "batch-xyz",
            "notify_parent": "on_all_done",
        })
        r2 = life.chat_action("main", {
            "op": "open",
            "relation": "sub",
            "title": "Worker 2",
            "prompt": "Task 2",
            "batch_id": "batch-xyz",
            "notify_parent": "on_all_done",
        })
        self.assertTrue(r1.get("ok") and r2.get("ok"))

        # Wait until Worker 1 finishes while Worker 2 is still blocked on gate_b.
        self.assertTrue(_wait_until(
            lambda: any(r.get("event") == "child_chat" and r.get("child") == r1["chat"] and r.get("state") == "done"
                        for r in life.chats.read("main")),
            timeout=5.0,
        ))
        time.sleep(0.15)
        self.assertEqual(len(woken), 0, "parent must not wake while sibling in same batch is still running")

        # Release Worker 2 -> parent wakes ONCE with both batch results.
        gate_b.set()
        self.assertTrue(_wait_until(lambda: len(woken) == 1, timeout=5.0))
        data = woken[0][2]["trigger_events"][0]["data"]
        self.assertEqual(data["batch_id"], "batch-xyz")
        batch_children = {item["chat"] for item in data.get("batch_results") or ()}
        self.assertEqual(batch_children, {r1["chat"], r2["chat"]})

    def test_context_fork_seeds_child_state_summary(self):
        life = self._make_life()
        life.levels["main"] = "owner"
        life.chats.record("main", "user", text="Let's design nested windows with max_depth=1.", from_owner=True)
        life.chats.record("main", "reply", text="Agreed: reuse kind='new' with parent_chat.")

        res = life.chat_action("main", {
            "op": "open",
            "relation": "sub",
            "title": "Forked implementation",
            "context": "fork",
        })
        self.assertTrue(res.get("ok"), res)
        child_id = res["chat"]
        from harness_agent.memory.state import read as read_json
        st = read_json(life.chats.folder(child_id) / "state.json", {})
        self.assertIn("Context forked from parent conversation", st.get("summary") or "")
        self.assertIn("max_depth=1", st.get("summary") or "")
        self.assertEqual(life.chats.meta(child_id).get("spawn_mode"), "fork")
        self.assertIsNotNone(life.chats.meta(child_id).get("forked_from_seq"))

    def test_l4_guardrails_external_depth_mode_proactive_and_owner_joined_archive(self):
        life = self._make_life()

        # 1. External/shared chat is refused.
        ext = "place-tg-grp"
        life.chats.ensure(ext, kind="place", title="Group", place="tg", thing="group:42")
        life.levels[ext] = "other"
        err_ext = life.chat_action(ext, {"op": "open", "relation": "new", "title": "Sneaky"})
        self.assertIn("error", err_ext)

        # 2. Max depth = 1: sub-window cannot open nested sub-window.
        life.levels["main"] = "owner"
        sub1 = life.chat_action("main", {"op": "open", "relation": "sub", "title": "Child 1"})
        self.assertTrue(sub1.get("ok"))
        cid = sub1["chat"]
        life.levels[cid] = "owner"
        err_depth = life.chat_action(cid, {"op": "open", "relation": "sub", "title": "Grandchild"})
        self.assertIn("max_depth=1", err_depth.get("error", ""))

        # 3. Mode monotonic attenuation: plan-mode parent cannot spawn auto/full child.
        life.chats.update("main", mode="plan")
        err_mode = life.chat_action("main", {"op": "open", "relation": "sub", "title": "Escalate", "mode": "full"})
        self.assertIn("cannot escalate", err_mode.get("error", ""))
        life.chats.update("main", mode="auto")

        # 4. Autonomous place policy: off refused; learn clamped to plan; explicit auto on learn refused.
        life.levels["main"] = "own"
        err_off = life.chat_action("main", {"op": "open", "relation": "new", "title": "Muted", "place": "muted_c"})
        self.assertIn("proactive policy is 'off'", err_off.get("error", ""))
        err_learn = life.chat_action("main", {"op": "open", "relation": "new", "title": "Learn Write", "place": "plain_b", "mode": "auto"})
        self.assertIn("proactive policy is 'learn'", err_learn.get("error", ""))
        ok_learn = life.chat_action("main", {"op": "open", "relation": "new", "title": "Learn Read", "place": "plain_b"})
        self.assertTrue(ok_learn.get("ok"), ok_learn)
        self.assertEqual(ok_learn["mode"], "plan")

        # 5. Owner-joined guard: once owner speaks in child window, agent cannot auto-archive it.
        life.levels["main"] = "owner"
        sub2 = life.chat_action("main", {"op": "open", "relation": "sub", "title": "Temp research"})
        self.assertTrue(sub2.get("ok"))
        cid2 = sub2["chat"]
        # Unjoined idle agent window CAN be archived.
        arch_ok = life.chat_action("main", {"op": "archive", "chat": cid2})
        self.assertTrue(arch_ok.get("ok"), arch_ok)
        self.assertTrue(life.chats.meta(cid2).get("archived"))

        # Joined agent window CANNOT be archived.
        life.chats.record(cid, "user", text="Wait, let me take over here.", from_owner=True)
        self.assertTrue(life.chats.meta(cid).get("owner_joined"))
        arch_refused = life.chat_action("main", {"op": "archive", "chat": cid})
        self.assertIn("owner has joined", arch_refused.get("error", ""))

    def test_host_new_chat_api_supports_parent_chat_and_fork(self):
        from harness_agent import host

        life = self._make_life()
        life.chats.record("place-repo_a", "user", text="Compare approach A and B", from_owner=True)
        life.chats.record("place-repo_a", "reply", text="Approach A is simpler.")

        class _Svc:
            def life(self, ident_id):
                return life

        class _Srv:
            background = {"agent": _Svc()}

        out = host.new_chat(_Srv(), {
            "identity": "default",
            "title": "Explore B",
            "parent_chat": "place-repo_a",
            "fork": True,
        })
        new_id = out["chat"]
        self.assertEqual(out["parent_chat"], "place-repo_a")
        meta = life.chats.meta(new_id)
        self.assertEqual(meta["parent_chat"], "place-repo_a")
        self.assertEqual(meta["place"], "repo_a")
        self.assertEqual(meta["spawn_mode"], "fork")
        self.assertEqual(meta["created_by"], "owner")

    def test_tui_and_cli_cross_frontend_chat_tree_and_child_chat_rendering(self):
        from harness.tui import agent as tui_agent

        chats = [
            {"chat": "main", "kind": "main", "title": "Main conversation", "parent_chat": None},
            {"chat": "chat-p1", "kind": "new", "title": "Feature A", "parent_chat": None},
            {"chat": "chat-s1", "kind": "new", "title": "Backend tests", "parent_chat": "chat-p1", "branch": "harness/sub"},
            {"chat": "chat-s0", "kind": "new", "title": "Main sub", "parent_chat": "main"},
            {"chat": "chat-orph", "kind": "new", "title": "Orphan", "parent_chat": "missing-parent"},
        ]
        ordered = tui_agent.order_chat_tree(chats)
        self.assertEqual(
            [(r["chat"], d) for r, d in ordered],
            [("main", 0), ("chat-s0", 1), ("chat-p1", 0), ("chat-s1", 1), ("chat-orph", 0)],
        )

        lines = tui_agent.lines({
            "event": "child_chat",
            "child": "chat-s1",
            "title": "Backend tests",
            "state": "done",
            "relation": "sub",
            "branch": "harness/sub",
            "summary": "All 16 tests passed.",
        })
        rendered = "\n".join(text for text, _ in lines)
        self.assertIn("sub-window", rendered)
        self.assertIn("Backend tests", rendered)
        self.assertIn("harness/sub", rendered)
        self.assertIn("All 16 tests passed.", rendered)

    def test_delegated_subwindow_skips_quiet_review_and_archives_immediately_on_child_done(self):
        """Ephemeral delegated sub-windows must not queue quiet learning reviews on completion,
        so parent `chat.child_done` -> `op='archive'` succeeds without `op='stop'` or wasted LLM wakes."""
        review_gate = threading.Event()
        review_started = threading.Event()
        woken = []
        quiet_reviews_submitted = []
        turn_ended_chats = []

        class _BlockSecondCallModel(Recorder):
            def __init__(self):
                super().__init__(["Child task complete.", "Should never run quiet review."])
                self.complete_calls = 0

            def complete(self, system, messages, **options):
                with self.lock:
                    self.complete_calls += 1
                    call_num = self.complete_calls
                if call_num >= 2:
                    review_started.set()
                    cancellation = options.get("cancellation")
                    deadline = time.monotonic() + 5.0
                    while not review_gate.is_set() and time.monotonic() < deadline:
                        if cancellation is not None:
                            cancellation.check()
                            cancellation.event.wait(timeout=0.02)
                        else:
                            time.sleep(0.02)
                return super().complete(system, messages, **options)

        model = _BlockSecondCallModel()
        life = self._make_life(model_factory=lambda: model, start=False)
        life.learning._uses_acp_backend = lambda: True
        orig_wake = life.wake
        orig_submit_review = life.submit_quiet_review
        orig_turn_ended = life.learning.turn_ended

        def _capture_wake(chat, why, **kw):
            woken.append((chat, why, kw))

        def _spy_submit_review(chat):
            quiet_reviews_submitted.append(chat)
            return orig_submit_review(chat)

        def _spy_turn_ended(chat, *, substantive=True):
            turn_ended_chats.append(chat)
            return orig_turn_ended(chat, substantive=substantive)

        life.wake = _capture_wake
        life.submit_quiet_review = _spy_submit_review
        life.learning.turn_ended = _spy_turn_ended
        life.levels["place-repo_a"] = "owner"
        life.start()
        try:
            res = life.chat_action("place-repo_a", {
                "op": "open",
                "relation": "sub",
                "title": "Short fix",
                "prompt": "Apply fix and reply.",
                "notify_parent": "on_done",
            })
            self.assertTrue(res.get("ok"), res)
            child_id = res["chat"]

            self.assertTrue(_wait_until(lambda: len(woken) >= 1, timeout=6.0), "parent should receive chat.child_done")
            triggers = woken[0][2].get("trigger_events") or []
            self.assertEqual(triggers[0]["kind"], "chat.child_done")
            self.assertEqual(triggers[0]["data"]["child"], child_id)

            # Give the background loop a brief window to process anything pushed to inbox.
            time.sleep(0.15)
            self.assertNotIn(child_id, turn_ended_chats)
            self.assertNotIn(child_id, life.learning.reviews)
            self.assertNotIn(child_id, quiet_reviews_submitted)
            self.assertFalse(review_started.is_set(), "ephemeral delegated child must not start a quiet review LLM turn")
            self.assertEqual(model.complete_calls, 1)
            self.assertEqual(life.learning._reviewing, 0)
            self.assertFalse(life._is_chat_active(child_id))

            # Immediate archive succeeds cleanly without calling op='stop'.
            arch = life.chat_action("place-repo_a", {"op": "archive", "chat": child_id})
            self.assertTrue(arch.get("ok"), arch)
            self.assertTrue(arch.get("archived"))
            self.assertTrue(life.chats.meta(child_id).get("archived"))
        finally:
            review_gate.set()
            life.wake = orig_wake
            life.submit_quiet_review = orig_submit_review
            life.learning.turn_ended = orig_turn_ended

    def test_archive_cancels_queued_review_only_job_without_reviewing_leak(self):
        """Archiving an idle standalone agent window with ONLY a queued `review_only` wake
        cancels that wake, clears `learning.reviews`, and decrements `learning._reviewing` to 0."""
        from harness_agent.runtime.life import Job

        life = self._make_life()
        life.levels["main"] = "owner"
        opened = life.chat_action("main", {
            "op": "open",
            "relation": "new",
            "title": "Standalone research",
            "notify_parent": "none",
        })
        self.assertTrue(opened.get("ok"), opened)
        win_id = opened["chat"]

        review_job = Job(
            "wake",
            win_id,
            why=["quiet learning review"],
            whose="own",
            node="quiet_review",
            review_only=True,
        )
        with life.learning._lock:
            life.learning._reviewing += 1
            life.learning.reviews[win_id] = time.time()
        with life._ready:
            life.queues.setdefault(win_id, []).append(review_job)

        self.assertTrue(life._is_chat_active(win_id))
        arch = life.chat_action("main", {"op": "archive", "chat": win_id})
        self.assertTrue(arch.get("ok"), arch)
        self.assertTrue(life.chats.meta(win_id).get("archived"))
        self.assertEqual(review_job.stopped, "window archived")
        self.assertTrue(review_job.done.is_set())
        self.assertFalse(life._is_chat_active(win_id))
        self.assertEqual(life.learning._reviewing, 0)
        self.assertNotIn(win_id, life.learning.reviews)

    def test_archive_interrupts_running_review_only_job_and_settles_cleanly(self):
        """Archiving a standalone agent window with ONLY a currently running `review_only` job
        interrupts it cleanly, waits for settlement, and leaves `_reviewing == 0`."""
        gate = threading.Event()
        entered = threading.Event()
        life = self._make_life(
            model_factory=lambda: _BlockingModel(
                ["Quiet review finished."],
                gate=gate,
                entered=entered,
                cancellable=True,
            ),
        )
        life.levels["main"] = "owner"
        try:
            opened = life.chat_action("main", {
                "op": "open",
                "relation": "new",
                "title": "Standalone running review",
                "notify_parent": "none",
            })
            self.assertTrue(opened.get("ok"), opened)
            win_id = opened["chat"]

            from harness_agent.places.chats import MAINTENANCE

            life.submit_quiet_review(win_id)
            self.assertTrue(entered.wait(timeout=5.0), "quiet review job should start running")
            # Decoupled maintenance lane: win_id stays non-busy while MAINTENANCE runs its review.
            self.assertFalse(life._is_chat_active(win_id))
            self.assertTrue(life._is_chat_active(MAINTENANCE))
            self.assertEqual(life.learning._reviewing, 1)

            arch = life.chat_action("main", {"op": "archive", "chat": win_id})
            self.assertTrue(arch.get("ok"), arch)
            self.assertTrue(life.chats.meta(win_id).get("archived"))
            self.assertFalse(life._is_chat_active(win_id))
            self.assertFalse(life._is_chat_active(MAINTENANCE))
            self.assertEqual(life.learning._reviewing, 0)
            self.assertNotIn(win_id, life.learning.reviews)
        finally:
            gate.set()

    def test_archive_still_refuses_active_or_queued_real_work(self):
        """`op='archive'` must still refuse when any non-`review_only` job is running or queued."""
        from harness_agent.runtime.life import Job

        gate = threading.Event()
        entered = threading.Event()
        life = self._make_life(
            model_factory=lambda: _BlockingModel(
                ["Real delegated work done."],
                gate=gate,
                block_on="Do real work",
                entered=entered,
                cancellable=True,
            ),
        )
        life.levels["main"] = "owner"
        try:
            # 1. Actively running delegated job must refuse archive.
            r1 = life.chat_action("main", {
                "op": "open",
                "relation": "sub",
                "title": "Active worker",
                "prompt": "Do real work",
                "notify_parent": "on_done",
            })
            self.assertTrue(r1.get("ok"), r1)
            cid1 = r1["chat"]
            self.assertTrue(entered.wait(timeout=5.0), "delegated job should be running")
            refused_active = life.chat_action("main", {"op": "archive", "chat": cid1})
            self.assertIn("currently running", refused_active.get("error", ""))
            self.assertFalse(life.chats.meta(cid1).get("archived"))
            gate.set()
            self.assertTrue(_wait_until(lambda: not life._is_chat_active(cid1), timeout=5.0))

            # 2. Queued real owner/delegated job (even alongside a review_only job) must refuse archive.
            r2 = life.chat_action("main", {
                "op": "open",
                "relation": "new",
                "title": "Queued work window",
                "notify_parent": "none",
            })
            self.assertTrue(r2.get("ok"), r2)
            cid2 = r2["chat"]
            review_job = Job("wake", cid2, why=["quiet learning review"], whose="own", review_only=True)
            real_job = Job("owner", cid2, text="Pending owner work")
            with life._ready:
                life.queues.setdefault(cid2, []).extend([review_job, real_job])
            refused_queued = life.chat_action("main", {"op": "archive", "chat": cid2})
            self.assertIn("currently running", refused_queued.get("error", ""))
            self.assertFalse(life.chats.meta(cid2).get("archived"))
            with life._ready:
                self.assertEqual(len(life.queues.get(cid2) or ()), 2)
                life.queues[cid2] = []
        finally:
            gate.set()

    def test_owner_joined_window_refuses_archive_and_keeps_quiet_review(self):
        """Once the owner joins an agent-spawned sub-window, `op='archive'` must still refuse
        AND normal quiet review must still be queued when the owner finishes a turn."""
        life = self._make_life(model_factory=lambda: Recorder(["Initial reply.", "Follow-up reply."]))
        life.levels["main"] = "owner"
        sub = life.chat_action("main", {
            "op": "open",
            "relation": "sub",
            "title": "Joined sub-window",
            "notify_parent": "on_done",
        })
        self.assertTrue(sub.get("ok"), sub)
        cid = sub["chat"]

        # Owner joins and completes a real turn in the sub-window.
        reply = life.say(cid, "Let me take over from here.", wait=True)
        self.assertFalse(reply.get("error"), reply)
        self.assertTrue(life.chats.meta(cid).get("owner_joined"))
        self.assertIn(cid, life.learning.reviews)

        refused = life.chat_action("main", {"op": "archive", "chat": cid})
        self.assertIn("owner has joined", refused.get("error", ""))
        self.assertFalse(life.chats.meta(cid).get("archived"))

    def test_stale_chat_quiet_and_submit_quiet_review_noop_on_archived_window(self):
        """Stale `('chat_quiet', archived_chat)` inbox items and `submit_quiet_review(archived_chat)`
        must be clean no-ops with zero jobs submitted and zero `_reviewing` leaks."""
        life = self._make_life(start=True)
        life.levels["main"] = "owner"
        opened = life.chat_action("main", {
            "op": "open",
            "relation": "new",
            "title": "Archived window",
            "notify_parent": "none",
        })
        self.assertTrue(opened.get("ok"), opened)
        cid = opened["chat"]
        arch = life.chat_action("main", {"op": "archive", "chat": cid})
        self.assertTrue(arch.get("ok"), arch)

        # 1. Direct submit_quiet_review on archived chat is a clean no-op.
        with life.learning._lock:
            life.learning.reviews[cid] = time.time()
        life.submit_quiet_review(cid)
        self.assertFalse(life._is_chat_active(cid))
        self.assertEqual(life.learning._reviewing, 0)
        self.assertNotIn(cid, life.learning.reviews)

        # 2. Stale ("chat_quiet", archived_chat) in inbox is ignored without routing.
        routed = []
        orig_route = life._route

        def _spy_route(chat, event):
            routed.append((chat, event))
            return orig_route(chat, event)

        life._route = _spy_route
        try:
            with life.learning._lock:
                life.learning.reviews[cid] = time.time()
            life.inbox.put(("chat_quiet", cid))
            self.assertTrue(_wait_until(lambda: cid not in life.learning.reviews, timeout=3.0))
            self.assertEqual([c for c, _ in routed if c == cid], [])
            self.assertFalse(life._is_chat_active(cid))
            self.assertEqual(life.learning._reviewing, 0)
        finally:
            life._route = orig_route

