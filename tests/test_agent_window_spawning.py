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

    def __init__(self, replies, *, gate: threading.Event | None = None, block_on: str | None = None):
        super().__init__(replies)
        self.gate = gate
        self.block_on = block_on

    def complete(self, system, messages, **options):
        if self.gate is not None:
            blob = " ".join(str(m.get("content") or "") for m in (messages or ()) if isinstance(m, dict))
            if self.block_on is None or self.block_on in blob:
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
        from harness_agent.life import Life
        from harness_agent.places import FolderPlace
        from harness_agent.state import Identity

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
        from harness_agent.scope import can_read_scope, nesting_depth, parent_scope_chat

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
        from harness_agent.state import read as read_json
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

