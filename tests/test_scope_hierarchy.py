"""Contract tests for the Scope Hierarchy & Target-Place Attribution model:
1. Pure scope lattice: strict one-way downward read visibility (`can_read_scope`) & external L4 isolation.
2. Folder-target helpers (`can_write_folder`, `find_command_foreign_place`) & L4 `_mediate_approval`
   consistent per-place authority across private chats (enforcing target `proactive`, `Norm_t`, and
   `other` isolation).
3. Autonomous delegation routing (`intend(place=...)`, `calendar(place=...)`) targets canonical
   `kind='place'` chats for cross-place delegation & calendar blocks, while explicit timed/follow-up
   intentions created inside an active private `kind='new'` thread wake and report back in that thread.
4. Realtime mid-turn self-echo suppression (`_sync_turn_folder_writes` + `_is_folder_self_echo`).
5. User-started non-worktree `new` threads defer concurrent `unhandled_world` wakes on the same folder.
6. Downward-only `state_snapshot()['visible_scopes']` and optional agent-judged `life.note_parent(...)`.
"""
import os
import tempfile
import time
from pathlib import Path
from unittest import TestCase, mock

import helpers  # noqa: F401
from test_agent_life import NoTasks, Recorder


class ScopeLatticeUnitTests(TestCase):
    def test_one_way_downward_read_visibility_and_external_isolation(self):
        from harness_agent.runtime.scope import can_read_scope, parent_scope_chat, scope_of

        root = scope_of("main", {"kind": "main"})
        place_a = scope_of("place-a", {"kind": "place", "place": "a"})
        place_b = scope_of("place-b", {"kind": "place", "place": "b"})
        thread_a = scope_of("c-t1", {"kind": "new", "place": "a"})
        thread_free = scope_of("c-t2", {"kind": "new"})
        shared = scope_of("place-tg-grp", {"kind": "place", "place": "tg", "thing": "group:42"})

        self.assertTrue(root.autonomous)
        self.assertTrue(place_a.autonomous)
        self.assertFalse(thread_a.autonomous)
        self.assertFalse(thread_free.autonomous)

        # Root sees all private scopes downward, never external.
        for target in (root, place_a, place_b, thread_a, thread_free):
            self.assertTrue(can_read_scope(root, target), f"root should read {target}")
        self.assertFalse(can_read_scope(root, shared))

        # Place A sees itself and its descendant threads only; never root, sibling place B, or external.
        self.assertTrue(can_read_scope(place_a, place_a))
        self.assertTrue(can_read_scope(place_a, thread_a))
        self.assertFalse(can_read_scope(place_a, root))
        self.assertFalse(can_read_scope(place_a, place_b))
        self.assertFalse(can_read_scope(place_a, thread_free))
        self.assertFalse(can_read_scope(place_a, shared))

        # Leaf thread sees only itself.
        self.assertTrue(can_read_scope(thread_a, thread_a))
        self.assertFalse(can_read_scope(thread_a, place_a))
        self.assertFalse(can_read_scope(thread_a, root))

        # External shared chat is completely isolated.
        self.assertTrue(can_read_scope(shared, shared))
        self.assertFalse(can_read_scope(shared, root))
        self.assertFalse(can_read_scope(shared, place_a))

        # Parent resolution along the private tree.
        finder = lambda pid: f"place-{pid}"
        self.assertIsNone(parent_scope_chat(root, finder))
        self.assertEqual(parent_scope_chat(place_a, finder), "main")
        self.assertEqual(parent_scope_chat(thread_a, finder), "place-a")
        self.assertEqual(parent_scope_chat(thread_free, finder), "main")
        self.assertIsNone(parent_scope_chat(shared, finder))

    def test_write_locality_and_shell_command_detection(self):
        from harness_agent.runtime.scope import can_write_folder, find_command_foreign_place, scope_of

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            proj_a = Path(tmp) / "sihan-machine"
            proj_b = Path(tmp) / "other-repo"
            for d in (ws, proj_a, proj_b):
                d.mkdir()
            reg = {"sihan": proj_a, "other": proj_b}
            root = scope_of("main", {"kind": "main"})
            place_a = scope_of("place-sihan", {"kind": "place", "place": "sihan"})

            # Main writes personal workspace -> allowed; writes registered project -> refused.
            self.assertEqual(can_write_folder(root, ws / "note.md", actor_folder=ws, registered_places=reg), (True, None))
            self.assertEqual(can_write_folder(root, proj_a / "SelfLearning.lean", actor_folder=ws, registered_places=reg), (False, "sihan"))

            # Place A writes inside A -> allowed; writes inside sibling B -> refused.
            self.assertEqual(can_write_folder(place_a, proj_a / "SelfLearning.lean", actor_folder=proj_a, registered_places=reg), (True, None))
            self.assertEqual(can_write_folder(place_a, proj_b / "app.py", actor_folder=proj_a, registered_places=reg), (False, "other"))

            # Read-only shell inspection downward is allowed (including powershell, cmd, python -c, pipes);
            # mutating commands in a foreign place are still caught.
            self.assertIsNone(find_command_foreign_place(root, f'cd "{proj_a}" && git status', actor_folder=ws, registered_places=reg))
            self.assertIsNone(find_command_foreign_place(root, f'git -C "{proj_a}" log -n 5', actor_folder=ws, registered_places=reg))
            self.assertIsNone(find_command_foreign_place(root, f'powershell -NoProfile -Command "Get-ChildItem \'{proj_a}\' | Select-Object Name"', actor_folder=ws, registered_places=reg))
            self.assertIsNone(find_command_foreign_place(root, f'cmd /c dir "{proj_a}"', actor_folder=ws, registered_places=reg))
            self.assertIsNone(find_command_foreign_place(root, f'python -c "import os; print(os.listdir(r\'{proj_a}\'))"', actor_folder=ws, registered_places=reg))
            self.assertIsNone(find_command_foreign_place(root, f'cd "{proj_a}" && echo "=== src ===" && ls -la', actor_folder=ws, registered_places=reg))
            self.assertEqual(find_command_foreign_place(root, f'cd "{proj_a}" && lake build', actor_folder=ws, registered_places=reg), "sihan")
            self.assertEqual(find_command_foreign_place(root, f'python -c "from pathlib import Path; Path(r\'{proj_a / "x.txt"}\').write_text(\'hi\')"', actor_folder=ws, registered_places=reg), "sihan")
            self.assertEqual(find_command_foreign_place(root, f'powershell -Command "Remove-Item \'{proj_a / "a.txt"}\'"', actor_folder=ws, registered_places=reg), "sihan")
            self.assertEqual(find_command_foreign_place(place_a, f'echo hi > "{proj_b / "x.txt"}"', actor_folder=proj_a, registered_places=reg), "other")


class ScopeHierarchyLifeTests(TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        self.env.start()
        self.proj_a = Path(self.folder.name) / "proj_a"
        self.proj_b = Path(self.folder.name) / "proj_b"
        self.proj_a.mkdir()
        self.proj_b.mkdir()

    def tearDown(self):
        self.env.stop()
        self.folder.cleanup()

    def _make_life(self, *, clock=None, model=None, orient_on_start=False):
        from harness_agent.runtime.life import Life
        from harness_agent.places.places import FolderPlace
        from harness_agent.memory.state import Identity

        life = Life(
            Identity("default"),
            model=model or (lambda: Recorder([])),
            tasks=lambda row: NoTasks(),
            clock=clock or time.time,
            orient_on_start=orient_on_start,
        )
        life.places["proj_a"] = FolderPlace({"id": "proj_a", "kind": "folder", "title": "Project A", "folder": str(self.proj_a), "proactive": "do"}, lambda *_: None)
        life.places["proj_b"] = FolderPlace({"id": "proj_b", "kind": "folder", "title": "Project B", "folder": str(self.proj_b), "proactive": "do"}, lambda *_: None)
        life.chats.ensure("place-proj_a", kind="place", title="Project A", place="proj_a")
        life.chats.ensure("place-proj_b", kind="place", title="Project B", place="proj_b")
        return life

    def test_l4_mediate_approval_enforces_consistent_target_place_policy_across_private_chats(self):
        life = self._make_life()
        home_row = life._home_place_row()
        life.levels["main"] = "owner"
        life.levels["place-proj_a"] = "own"

        # Main reading and editing connected proj_a (proactive='do') -> allowed consistently.
        ok_read, _ = life._mediate_approval("main", home_row, {"tool": "read_file", "input": {"path": str(self.proj_a / "README.md")}})
        self.assertTrue(ok_read)
        ok_write, reason_write = life._mediate_approval("main", home_row, {"tool": "write_file", "input": {"path": str(self.proj_a / "a.py"), "content": "x = 1"}})
        self.assertTrue(ok_write, f"expected consistent owner write to connected proj_a: {reason_write}")

        # Main running read-only or mutating shell command in connected proj_a (proactive='do') -> allowed.
        ok_git, _ = life._mediate_approval("main", home_row, {"tool": "run_command", "input": {"command": f'cd "{self.proj_a}" && git status'}})
        self.assertTrue(ok_git)
        ok_mut, reason_mut = life._mediate_approval("main", home_row, {"tool": "run_command", "input": {"command": f'cd "{self.proj_a}" && python build.py'}})
        self.assertTrue(ok_mut, f"expected consistent owner command in connected proj_a: {reason_mut}")

        # Project A writing inside Project A or sibling Project B (both proactive='do') -> allowed.
        ok_own, _ = life._mediate_approval("place-proj_a", life.places["proj_a"].row, {"tool": "write_file", "input": {"path": str(self.proj_a / "ok.py"), "content": "1"}})
        self.assertTrue(ok_own)
        ok_sib, reason_sib = life._mediate_approval("place-proj_a", life.places["proj_a"].row, {"tool": "write_file", "input": {"path": str(self.proj_b / "ok.py"), "content": "1"}})
        self.assertTrue(ok_sib, f"expected consistent autonomous write to proactive=do sibling proj_b: {reason_sib}")

        # When target Project B is proactive='learn', autonomous writes from BOTH main and place-proj_a are refused,
        # while reads remain allowed.
        life.places["proj_b"].row["proactive"] = "learn"
        life.levels["main"] = "own"
        for cid, row in (("main", home_row), ("place-proj_a", life.places["proj_a"].row)):
            ok_r, _ = life._mediate_approval(cid, row, {"tool": "read_file", "input": {"path": str(self.proj_b / "README.md")}})
            self.assertTrue(ok_r)
            ok_w, reason_w = life._mediate_approval(cid, row, {"tool": "write_file", "input": {"path": str(self.proj_b / "bad.py"), "content": "1"}})
            self.assertFalse(ok_w)
            self.assertIn("learn", reason_w.lower())

    def test_place_routing_targets_canonical_place_chat_for_delegation_and_calendar(self):
        now = [1_760_000_000.0]
        life = self._make_life(clock=lambda: now[0])
        life.chats.ensure("c-new-a", kind="new", title="User thread A", place="proj_a")
        life.chats.ensure("c-new-free", kind="new", title="User thread free")

        woken = []
        life._answer = lambda chat, taken, event=None: woken.append((chat, taken["node"], (event or {}).get("kind")))

        # Intention created from main for proj_a routes strictly to place-proj_a (not main, not c-new-a).
        life.intend("main", {"what": "work on proj_a", "place": "proj_a", "in_minutes": 0})
        life._intentions_due(now[0])
        self.assertTrue(any(c == "place-proj_a" and k == "intention.due" for c, _, k in woken))
        self.assertFalse(any(c == "c-new-a" for c, _, _ in woken))

        # Cross-place delegation from a `new` thread targets the destination canonical `place` chat.
        woken.clear()
        life.intend("c-new-a", {"what": "delegate to proj_b", "place": "proj_b", "in_minutes": 0})
        life._intentions_due(now[0])
        self.assertTrue(any(c == "place-proj_b" and k == "intention.due" for c, _, k in woken))
        self.assertFalse(any(c == "c-new-a" for c, _, _ in woken))

        woken.clear()
        life.intend("c-new-free", {"what": "delegate to proj_a", "place": "proj_a", "in_minutes": 0})
        life._intentions_due(now[0])
        self.assertTrue(any(c == "place-proj_a" and k == "intention.due" for c, _, k in woken))
        self.assertFalse(any(c == "c-new-free" for c, _, _ in woken))

        # Calendar entry with place="proj_a" routes strictly to place-proj_a when due.
        woken.clear()
        life.levels["main"] = "owner"
        added = life._calendar_action("main", {"op": "add", "title": "proj_a review", "at": now[0] + 60, "place": "proj_a"})
        self.assertEqual(added["added"]["place"], "proj_a")
        now[0] += 120
        life._calendar_due(now[0])
        self.assertTrue(any(c == "place-proj_a" and k == "calendar.due" for c, _, k in woken))
        self.assertFalse(any(c in ("main", "c-new-a") for c, _, _ in woken))

    def test_new_thread_explicit_intentions_wake_originating_thread(self):
        now = [1_760_000_000.0]
        life = self._make_life(clock=lambda: now[0])
        life.chats.ensure("c-new-a", kind="new", title="User thread A", place="proj_a")
        life.chats.ensure("c-new-free", kind="new", title="User thread free")

        # Scope autonomy stays False for `new` threads so passive world/idle events never spam them.
        self.assertFalse(life.scope("c-new-a").autonomous)
        self.assertFalse(life.scope("c-new-free").autonomous)

        seen_views = []
        orig_judge = life.tree.judge

        def _spy_judge(view):
            seen_views.append((view.get("facts", {}).get("chat"), view.get("facts", {}).get("chat_place")))
            return orig_judge(view)

        woken = []
        life._answer = lambda chat, taken, event=None: woken.append((chat, taken["node"], (event or {}).get("kind")))

        with mock.patch.object(life.tree, "judge", side_effect=_spy_judge):
            # 1. Free `new` thread with no place -> wakes originating thread.
            life.intend("c-new-free", {"what": "check back in free thread", "in_minutes": 0})
            life._intentions_due(now[0])
            self.assertEqual([(c, k) for c, _, k in woken], [("c-new-free", "intention.due")])
            self.assertEqual(seen_views[-1], ("c-new-free", None))

            # 2. Place-bound `new` thread with no place -> wakes originating thread.
            woken.clear()
            life.intend("c-new-a", {"what": "check back in thread A", "in_minutes": 0})
            life._intentions_due(now[0])
            self.assertEqual([(c, k) for c, _, k in woken], [("c-new-a", "intention.due")])
            self.assertEqual(seen_views[-1], ("c-new-a", "proj_a"))

            # 3. Place-bound `new` thread with same place (by id or title) -> wakes originating thread.
            woken.clear()
            life.intend("c-new-a", {"what": "check proj_a run", "place": "proj_a", "in_minutes": 0})
            life._intentions_due(now[0])
            self.assertEqual([(c, k) for c, _, k in woken], [("c-new-a", "intention.due")])
            self.assertEqual(seen_views[-1], ("c-new-a", "proj_a"))

            woken.clear()
            life.intend("c-new-a", {"what": "check Project A run", "place": "Project A", "in_minutes": 0})
            life._intentions_due(now[0])
            self.assertEqual([(c, k) for c, _, k in woken], [("c-new-a", "intention.due")])
            self.assertEqual(seen_views[-1], ("c-new-a", "proj_a"))

    def test_archived_deleted_worker_and_shared_intentions_fallback_cleanly(self):
        now = [1_760_000_000.0]
        life = self._make_life(clock=lambda: now[0])
        life.chats.ensure("c-archived", kind="new", title="Archived A", place="proj_a")
        life.chats.archive("c-archived", True)
        life.chats.ensure("c-deleted", kind="new", title="Deleted A", place="proj_a")
        life.chats.ensure("c-worker-flag", kind="new", title="Worker flag", place="proj_a")
        life.chats.update("c-worker-flag", worker=True)
        life.chats.ensure("c-worker-rel", kind="new", title="Worker rel", place="proj_a")
        life.chats.update("c-worker-rel", relation="worker")
        life.chats.ensure("c-new-a", kind="new", title="Active A", place="proj_a")
        life.chats.ensure("place-tg-grp", kind="place", title="TG Group", place="tg", thing="group:42")

        woken = []
        life._answer = lambda chat, taken, event=None: woken.append((chat, taken["node"], (event or {}).get("kind")))

        # Archived `new` thread -> falls back to canonical place chat or main.
        life.intend("c-archived", {"what": "archived place follow-up", "place": "proj_a", "in_minutes": 0})
        life.intend("c-archived", {"what": "archived plain follow-up", "in_minutes": 0})
        life._intentions_due(now[0])
        self.assertEqual([c for c, _, _ in woken], ["place-proj_a", "main"])

        # Deleted `new` thread -> falls back to canonical place chat or main.
        woken.clear()
        life.intend("c-deleted", {"what": "deleted place follow-up", "place": "proj_a", "in_minutes": 0})
        life.intend("c-deleted", {"what": "deleted plain follow-up", "in_minutes": 0})
        life.chats.delete("c-deleted")
        life._intentions_due(now[0])
        self.assertEqual([c for c, _, _ in woken], ["place-proj_a", "main"])

        # Worker `new` threads (either `worker=True` or `relation="worker"`) never wake themselves.
        woken.clear()
        life.intentions.append({"id": "iw1", "what": "worker flag follow-up", "kind": "act", "status": "active", "chat": "c-worker-flag", "place": "proj_a", "at": now[0]})
        life.intentions.append({"id": "iw2", "what": "worker rel follow-up", "kind": "act", "status": "active", "chat": "c-worker-rel", "at": now[0]})
        life._intentions_due(now[0])
        self.assertEqual([c for c, _, _ in woken], ["place-proj_a", "main"])

        # Shared-room, `others=True`, and `untrusted_source=True` intentions never wake `new` or shared threads.
        woken.clear()
        life.intentions.append({"id": "is1", "what": "shared room follow-up", "kind": "act", "status": "active", "chat": "place-tg-grp", "at": now[0]})
        life.intentions.append({"id": "is2", "what": "others flag follow-up", "kind": "act", "status": "active", "chat": "c-new-a", "others": True, "place": "proj_a", "at": now[0]})
        life.intentions.append({"id": "is3", "what": "untrusted follow-up", "kind": "act", "status": "active", "chat": "c-new-a", "untrusted_source": True, "at": now[0]})
        life._intentions_due(now[0])
        self.assertEqual([c for c, _, _ in woken], ["main", "place-proj_a", "main"])
        self.assertFalse(any(c in ("place-tg-grp", "c-new-a") for c, _, _ in woken))

    def test_end_to_end_new_thread_intention_wakes_and_delivers_in_originating_thread(self):
        now = [1_760_000_000.0]
        model = Recorder([
            '<python>\nlife.send("Follow-up report delivered in thread A")\n</python>',
            "<done>reported back to originating thread</done>",
        ])
        life = self._make_life(clock=lambda: now[0], model=lambda: model, orient_on_start=False)
        life.chats.ensure("c-new-a", kind="new", title="Comparing experiments", place="proj_a")
        life.start()
        try:
            life.intend("c-new-a", {"what": "check experiment results", "place": "proj_a", "in_minutes": 0})
            life._intentions_due(now[0])
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                any_reply = any(
                    r.get("event") == "reply"
                    for cid in ("c-new-a", "place-proj_a", "main")
                    for r in life.chats.read(cid)
                )
                if any_reply and not life.busy and not life._queued:
                    break
                time.sleep(0.05)

            thread_records = life.chats.read("c-new-a")
            thread_replies = [r for r in thread_records if r.get("event") == "reply"]
            thread_reactions = [r for r in thread_records if r.get("event") == "reaction"]
            self.assertTrue(
                any("Follow-up report delivered in thread A" in str(r.get("text") or "") for r in thread_replies),
                f"expected follow-up reply in c-new-a, got records={thread_records}",
            )
            self.assertTrue(any(r.get("node") == "intention_due" for r in thread_reactions))

            place_records = life.chats.read("place-proj_a")
            self.assertFalse(any(r.get("event") in ("reply", "reaction") for r in place_records), f"place-proj_a was unexpectedly woken: {place_records}")
        finally:
            life.close()

    def test_new_thread_is_strictly_reactive_and_busy_new_thread_coalesces_place_world_wake(self):
        life = self._make_life()
        life.chats.ensure("c-new-a", kind="new", title="User editing A", place="proj_a")
        life.chats.ensure("c-new-wt", kind="new", title="Worktree thread", place="proj_a")
        life.chats.update("c-new-wt", copy={"folder": str(self.proj_a / "wt"), "branch": "feat"})

        answers = []
        life._answer = lambda chat, taken, event=None: answers.append((chat, taken["node"]))

        # World event sent to a `new` thread is strictly dropped (reactive-only).
        life._route("c-new-a", {"kind": "folder.changed", "scope": "world", "place": "proj_a", "data": {"files": ["x.py"]}})
        self.assertEqual(answers, [])

        # While non-worktree `new` thread on proj_a is busy, world event on place-proj_a coalesces (no unhandled_world wake).
        life.busy.add("c-new-a")
        self.assertTrue(life._place_has_busy_thread("proj_a"))
        life._route("place-proj_a", {"kind": "folder.changed", "scope": "world", "place": "proj_a", "data": {"files": ["x.py"]}})
        self.assertFalse(any(node == "unhandled_world" for _, node in answers))

        # Worktree-isolated thread does NOT mark the shared physical folder busy.
        life.busy.discard("c-new-a")
        life.busy.add("c-new-wt")
        self.assertFalse(life._place_has_busy_thread("proj_a"))

    def test_realtime_mid_turn_self_echo_suppression(self):
        life = self._make_life()
        place_obj = life.places["proj_a"]
        before = place_obj._snapshot()
        life.busy.add("place-proj_a")
        life._turn_folder_snaps["place-proj_a"] = ("proj_a", place_obj, before)

        # Agent writes a file mid-turn (before `finally` runs): immediately recognized as self-echo.
        f_agent = self.proj_a / "generated.lean"
        f_agent.write_text("-- proof\n", encoding="utf-8")
        self.assertTrue(life._is_folder_self_echo("proj_a", {"files": ["generated.lean"]}))

        # External edit after the turn ends is NOT falsely suppressed.
        life.busy.discard("place-proj_a")
        life._turn_folder_snaps.pop("place-proj_a", None)
        f_ext = self.proj_a / "external.lean"
        f_ext.write_text("-- human edit\n", encoding="utf-8")
        self.assertFalse(life._is_folder_self_echo("proj_a", {"files": ["external.lean"]}))

    def test_downward_only_state_snapshot_and_optional_note_parent(self):
        life = self._make_life()
        life.chats.ensure("c-new-a", kind="new", title="Thread A", place="proj_a")
        life.chats.ensure("c-new-b", kind="new", title="Thread B", place="proj_b")
        life.chats.ensure("place-tg-grp", kind="place", title="TG Group", place="tg", thing="group:99")

        main_vis = {s["chat"] for s in life.state_snapshot("main")["visible_scopes"]}
        self.assertTrue({"place-proj_a", "place-proj_b", "c-new-a", "c-new-b"} <= main_vis)
        self.assertNotIn("place-tg-grp", main_vis)

        pa_vis = {s["chat"] for s in life.state_snapshot("place-proj_a")["visible_scopes"]}
        self.assertEqual(pa_vis, {"c-new-a"})

        ext_vis = life.state_snapshot("place-tg-grp")["visible_scopes"]
        self.assertEqual(ext_vis, [])

        # Optional upward communication via note_parent: place-proj_a -> main (no recursive wake).
        res = life.note_parent("place-proj_a", {"text": "Theorem 1 compiles cleanly."})
        self.assertTrue(res.get("posted"))
        self.assertEqual(res.get("parent"), "main")
        main_replies = [r for r in life.chats.read("main") if r.get("event") == "reply"]
        self.assertTrue(any("[Project A] Theorem 1 compiles cleanly." in r["text"] for r in main_replies))

        # Root has no parent; external shared chat is refused at L4.
        self.assertIn("error", life.note_parent("main", {"text": "hello"}))
        self.assertIn("error", life.note_parent("place-tg-grp", {"text": "injected"}))
