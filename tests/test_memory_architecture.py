"""End-to-end contract tests for scoped, bounded, recallable, and consolidated agent memory."""
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)

from harness.runtime.decision.model import ChatReply, ScriptedChat
from harness_agent.runtime.life import Life
from harness_agent.runtime.session import Session
from harness_agent.memory.state import (
    ENTRY_CHARS,
    HOT_GLOBAL_CHARS,
    HOT_INDEX_CHARS,
    HOT_MEMORY_CHARS,
    Identity,
    _entry_text,
)


class _DummyTasks:
    def submit(self, goal, *, library=None, granted=None):
        return "run-1"

    def observe(self, run, after=-1):
        return {"run": run, "status": "ended", "summary": {"status": "finished"}, "answer": "ok"}

    def status(self, run):
        return "FINISHED"


class _CapturingChat(ScriptedChat):
    def __init__(self, responses):
        super().__init__(responses)
        self.seen = []

    def complete(self, system, messages, **kwargs):
        self.seen.append((system, messages))
        return super().complete(system, messages)


class ScopedBoundedMemoryTests(TestCase):
    def test_scope_isolation_and_same_key_across_projects(self):
        with tempfile.TemporaryDirectory() as root:
            ident = Identity("default", root=root)
            ident.remember("tone", "Reply in concise Chinese", source="main", expected=0, scope="global")
            ident.remember("owner_secret", "Owner personal phone 555-0199", source="main", expected=1, scope="global", visibility="private")
            ident.remember("test_cmd", "pytest -q tests/a", source="c-a", expected=2, scope="project", place="proj-a")
            ident.remember("proj_secret", "Internal NDA codename", source="c-a", expected=3, scope="project", place="proj-a", visibility="private")
            ident.remember("test_cmd", "npm test -- b", source="c-b", expected=4, scope="project", place="proj-b")
            ident.remember("group_rule", "Team stands up at 9am", source="g1", expected=5, scope="chat", chat="grp-1")

            # Same key in two projects must not overwrite each other on disk.
            view_a = ident.memory(chat="c-a", place="proj-a", private=True)["entries"]
            view_b = ident.memory(chat="c-b", place="proj-b", private=True)["entries"]
            view_gen = ident.memory(chat="main", place=None, private=True)["entries"]
            view_grp = ident.memory(chat="grp-1", place="proj-a", private=False)["entries"]

            self.assertEqual(view_a["test_cmd"]["text"], "pytest -q tests/a")
            self.assertEqual(view_a["tone"]["text"], "Reply in concise Chinese")
            self.assertIn("owner_secret", view_a)
            self.assertIn("proj_secret", view_a)
            self.assertNotIn("group_rule", view_a)

            self.assertEqual(view_b["test_cmd"]["text"], "npm test -- b")
            self.assertEqual(view_b["tone"]["text"], "Reply in concise Chinese")
            self.assertNotIn("proj_secret", view_b)

            self.assertEqual(set(view_gen), {"tone", "owner_secret"})
            # Shared room sees shared memories (global + matching place + own chat),
            # while visibility="private" entries stay strictly L4-blocked.
            self.assertEqual(set(view_grp), {"group_rule", "tone", "test_cmd"})
            self.assertNotIn("owner_secret", view_grp)
            self.assertNotIn("proj_secret", view_grp)

            index_md = (ident.directory / "MEMORY.md").read_text(encoding="utf-8")
            self.assertIn("(private)", index_md)
            self.assertIn("(private, private)", index_md)
            self.assertIn("(project:proj-a)", index_md)
            self.assertIn("(project:proj-a, private)", index_md)
            self.assertIn("(project:proj-b)", index_md)

    def test_hot_budget_ceiling_overflow_index_and_legacy_compat(self):
        with tempfile.TemporaryDirectory() as root:
            ident = Identity("default", root=root)
            # Legacy file without place/tier fields still loads as global/core.
            legacy_path = ident.directory / "memory" / "legacy-00000000.md"
            legacy_path.write_text("---\nkey: \"legacy_pref\"\nscope: \"private\"\nsource: \"old\"\nupdated: 1.0\n---\nUse 4 spaces.\n", encoding="utf-8")

            rev = ident.rebuild_memory_index()["revision"]
            for i in range(20):
                ident.remember(f"glob_{i:02d}", f"Global preference {i}: " + ("g" * 900), source="main", expected=rev, scope="private")
                rev += 1
            for i in range(15):
                ident.remember(f"proj_a_{i:02d}", f"Project A fact {i}: " + ("a" * 900), source="ca", expected=rev, scope="project", place="proj-a")
                rev += 1
            for i in range(5):
                ident.remember(f"proj_b_{i:02d}", f"Project B secret {i}: " + ("b" * 900), source="cb", expected=rev, scope="project", place="proj-b")
                rev += 1

            ctx_a = ident.memory_context(chat="ca", place="proj-a", private=True)
            self.assertLessEqual(ctx_a["stats"]["hot_chars"], HOT_MEMORY_CHARS)
            self.assertLessEqual(ctx_a["stats"]["index_chars"], HOT_INDEX_CHARS)
            self.assertGreater(ctx_a["stats"]["overflow"], 0)
            self.assertTrue(ctx_a.get("more"))
            blob_a = json.dumps(ctx_a, ensure_ascii=False)
            self.assertNotIn("proj_b_", blob_a)
            self.assertNotIn("Project B secret", blob_a)

            ctx_gen = ident.memory_context(chat="main", place=None, private=True)
            self.assertLessEqual(ctx_gen["stats"]["hot_chars"], HOT_GLOBAL_CHARS)
            self.assertNotIn("project", ctx_gen)
            # Legacy entry exists in store even if pushed out of hot slice by newer entries.
            self.assertIn("legacy_pref", ident.memory(chat="main", place=None, private=True)["entries"])

    def test_scoped_recall_active_archive_cjk_and_recency(self):
        with tempfile.TemporaryDirectory() as root:
            ident = Identity("default", root=root)
            ident.remember("venv_path", "本项目测试请使用虚拟环境 tmp-usable/venv 跑 pytest", source="ca", expected=0, scope="project", place="proj-a")
            ident.remember("release_note", "Always run release.py check-pr before merge", source="ca", expected=1, scope="project", place="proj-a")
            ident.remember("global_lang", "用户偏好简体中文回复", source="main", expected=2, scope="global")
            ident.remember("other_secret", "Project B uses Poetry 虚拟环境", source="cb", expected=3, scope="project", place="proj-b")

            # Archive release_note and confirm recall still finds it inside proj-a, never in proj-b.
            ident.archive_memory("release_note", expected=4, scope="project", place="proj-a", reason="cold")
            hits_cjk = ident.recall("虚拟环境", chat="ca", place="proj-a", private=True)
            self.assertEqual([h["key"] for h in hits_cjk], ["venv_path"])

            hits_arch = ident.recall("check-pr", chat="ca", place="proj-a", private=True, include_archive=True)
            self.assertEqual(len(hits_arch), 1)
            self.assertEqual(hits_arch[0]["key"], "release_note")
            self.assertEqual(hits_arch[0]["tier"], "archive")

            # Project B cannot recall Project A's active or archived entries.
            self.assertEqual(ident.recall("check-pr", chat="cb", place="proj-b", private=True), [])
            hits_b = ident.recall("虚拟环境", chat="cb", place="proj-b", private=True)
            self.assertEqual([h["key"] for h in hits_b], ["other_secret"])

    def test_session_end_to_end_remember_recall_forget_and_shared_guard(self):
        with tempfile.TemporaryDirectory() as root:
            ident = Identity("default", root=root)
            # Pre-seed Project B + an archived Project A note + 30 large global notes to prove prompt stays bounded.
            rev = 0
            ident.remember("b_only", "Never leak to A", source="cb", expected=rev, scope="project", place="proj-b")
            rev += 1
            ident.remember("old_deploy", "Deploy via scripts/deploy_alpha.sh", source="ca", expected=rev, scope="project", place="proj-a")
            rev += 1
            ident.archive_memory("old_deploy", expected=rev, scope="project", place="proj-a", reason="stale")
            rev += 1
            for i in range(30):
                ident.remember(f"bulk_{i:02d}", f"Bulk note {i} " + ("x" * 950), source="main", expected=rev, scope="private")
                rev += 1

            prog = (
                "<python>\n"
                "life.remember('build_cmd', 'cargo tauri build')\n"
                "life.remember('editor_pref', 'VS Code', scope='global')\n"
                "life.remember('private_pin', 'PIN-9941', scope='global', visibility='private')\n"
                "recalled = life.recall('deploy_alpha')\n"
                "cross = life.recall('Never leak')\n"
                "life.forget('build_cmd')\n"
                "print('RECALLED:', recalled['matches'][0]['key'], 'CROSS:', len(cross['matches']))\n"
                "</python>"
            )
            model = _CapturingChat([prog, "All done"])
            sess = Session(ident, model, session="chat-a", bound_place="proj-a")
            try:
                self.assertEqual(sess.turn("Manage memory"), "All done")
                recall_outcomes = [r for r in sess.chats.read("chat-a") if r.get("event") == "outcome" and r.get("verb") == "recall"]
            finally:
                sess.close()

            # Single-brain system prompt stayed strictly bounded and never contained Project B memory.
            first_sys = model.seen[0][0]
            self.assertLess(len(first_sys), 14000)
            self.assertNotIn("Never leak to A", first_sys)

            # Verify default scope landed in proj-a (then forgotten), global landed in private, and recall hit archive.
            entries_a = ident.memory(chat="chat-a", place="proj-a", private=True)["entries"]
            self.assertNotIn("build_cmd", entries_a)
            self.assertEqual(entries_a["editor_pref"]["scope"], "private")
            self.assertEqual(entries_a["private_pin"]["visibility"], "private")
            self.assertEqual(recall_outcomes[0]["result"]["matches"][0]["key"], "old_deploy")
            self.assertEqual(recall_outcomes[1]["result"]["matches"], [])

            # Shared group chat sees shared global memory, cannot see visibility='private' memory,
            # and cannot write scope='project'/'global'.
            grp_prog = (
                "<python>\n"
                "err = None\n"
                "try:\n"
                "    life.remember('leak', 'bad', scope='project')\n"
                "except Exception as e:\n"
                "    err = str(e)\n"
                "print('ERR:', err)\n"
                "</python>"
            )
            grp_model = _CapturingChat([grp_prog, "Refused"])
            grp_sess = Session(ident, grp_model, session="chat-grp",
                               place={"id": "qq-grp", "title": "Group", "verbs": {}, "others": True})
            try:
                self.assertEqual(grp_sess.turn("Try leak"), "Refused")
            finally:
                grp_sess.close()
            self.assertNotIn("leak", ident.memory()["entries"])
            grp_prompt_blob = grp_model.seen[0][0] + "\n" + json.dumps(grp_model.seen[0][1], ensure_ascii=False)
            self.assertIn("VS Code", grp_prompt_blob)
            self.assertNotIn("PIN-9941", grp_prompt_blob)

    def test_builtin_review_dedups_and_routes_project_scope(self):
        with tempfile.TemporaryDirectory() as root:
            ident = Identity("default", root=root)
            ident.remember("test_cmd", "old pytest command", source="c1", expected=0, scope="project", place="proj-a")
            captured = []

            class ReviewModel:
                model = "mock"

                def complete(self, system, messages, **kwargs):
                    captured.append((system, json.loads(messages[0]["content"])))
                    return ChatReply(
                        text=json.dumps({
                            "propose": "memory",
                            "key": "test_cmd",
                            "text": "Run tmp-usable/venv/Scripts/python.exe -m unittest",
                            "scope": "project",
                        }),
                        usage={"input_tokens": 50, "output_tokens": 20, "cost_usd": 0.0},
                    )

            life = Life(ident, tasks=lambda row: _DummyTasks())
            life.review_model = lambda: ReviewModel()
            chat_id = life.chats.new("Proj A chat")
            life.chats.update(chat_id, place="proj-a")
            life.chats.record(chat_id, "user", text="Remember our new unittest command")
            life.chats.record(chat_id, "reply", text="Got it")

            res = life.learning.review(chat_id)
            self.assertEqual(res["learned"], "test_cmd")
            self.assertEqual(res["scope"], "project")
            self.assertEqual(res["place"], "proj-a")

            # Verify existing memory index & place were supplied to the review model.
            known = captured[0][1]["you_know"]
            self.assertEqual(known["place"], "proj-a")
            self.assertEqual([m["key"] for m in known["memory"]], ["test_cmd"])

            # Updated in place: still exactly 1 active entry, no duplicate created.
            active_files = list((ident.directory / "memory").glob("*.md"))
            self.assertEqual(len(active_files), 1)
            self.assertIn("tmp-usable/venv", ident.memory(place="proj-a")["entries"]["test_cmd"]["text"])

    def test_builtin_dream_consolidates_duplicates_and_archives_stale(self):
        with tempfile.TemporaryDirectory() as root:
            now = 2_000_000_000.0
            ident = Identity("default", root=root)
            ident.set_setting("proactive", "on")

            # Create 26 entries: 1 exact duplicate + 15 old (>30d) entries + 10 fresh entries (2 semantic dupes).
            mem_dir = ident.directory / "memory"
            for i in range(15):
                entry = {"text": f"Old note {i}", "source": "s", "updated": now - 40 * 86400, "scope": "private"}
                (mem_dir / f"old-{i:02d}.md").write_text(_entry_text(f"old_{i:02d}", entry), encoding="utf-8")
            (mem_dir / "dup-old.md").write_text(
                _entry_text("dup_old", {"text": "Prefer uv over pip", "source": "s", "updated": now - 5 * 86400, "scope": "private"}),
                encoding="utf-8",
            )
            (mem_dir / "dup-new.md").write_text(
                _entry_text("dup_new", {"text": "Prefer uv over pip", "source": "s", "updated": now - 100, "scope": "private"}),
                encoding="utf-8",
            )
            for i in range(10):
                entry = {"text": f"Fresh note {i}", "source": "s", "updated": now - 60 * (i + 1), "scope": "private"}
                (mem_dir / f"fresh-{i:02d}.md").write_text(_entry_text(f"fresh_{i:02d}", entry), encoding="utf-8")
            (mem_dir / "sem-a.md").write_text(
                _entry_text("pkg_mgr_1", {"text": "Use pnpm for frontend", "source": "s", "updated": now - 50, "scope": "private"}),
                encoding="utf-8",
            )
            (mem_dir / "sem-b.md").write_text(
                _entry_text("pkg_mgr_2", {"text": "Frontend always uses pnpm", "source": "s", "updated": now - 40, "scope": "private"}),
                encoding="utf-8",
            )
            ident.rebuild_memory_index()

            class DreamModel:
                model = "mock"

                def complete(self, system, messages, **kwargs):
                    return ChatReply(
                        text=json.dumps({
                            "merge": [{
                                "into": "pkg_mgr_1",
                                "scope": "private",
                                "place": None,
                                "from": ["pkg_mgr_2"],
                                "text": "Always use pnpm for frontend packages",
                            }],
                            "archive": [],
                        }),
                        usage={"input_tokens": 80, "output_tokens": 40, "cost_usd": 0.0},
                    )

            life = Life(ident, tasks=lambda row: _DummyTasks(), clock=lambda: now)
            life.review_model = lambda: DreamModel()
            res = life.learning.dream()

            mem_res = res["memory"]
            self.assertIn("dup_old", mem_res["archived"])
            self.assertIn("pkg_mgr_1", mem_res["merged"])
            # Stale old entries beyond the 12 newest were archived into memory/archive/ and remain recallable + restorable.
            archived_keys = {r["key"] for r in ident._all_entries(archived=True)}
            self.assertIn("dup_old", archived_keys)
            self.assertIn("pkg_mgr_2", archived_keys)
            self.assertIn("old_00", archived_keys)

            self.assertEqual(ident.memory()["entries"]["pkg_mgr_1"]["text"], "Always use pnpm for frontend packages")
            self.assertTrue(ident.recall("Old note 0", include_archive=True))

            # Restore brings an archived entry back to active memory.
            ident.restore_memory("old_00", expected=ident.memory()["revision"])
            self.assertIn("old_00", ident.memory()["entries"])

            dreams_md = (ident.directory / "DREAMS.md").read_text(encoding="utf-8")
            self.assertIn("Memory merged:", dreams_md)
            self.assertIn("Memory archived:", dreams_md)

    def test_rules_api_and_mentions_enforce_scope_validation_and_archive(self):
        from harness_app.host import rules

        with tempfile.TemporaryDirectory() as tmp:
            agents_dir = Path(tmp) / "agents"
            proj_a_dir = Path(tmp) / "repo-a"
            proj_b_dir = Path(tmp) / "repo-b"
            proj_a_dir.mkdir()
            proj_b_dir.mkdir()
            with mock.patch.dict(os.environ, {"HARNESS_HOME": tmp}):
                ident = Identity("default", root=agents_dir)
                places = {
                    "proj-a": SimpleNamespace(id="proj-a", kind="folder", row={"kind": "folder", "title": "folder · repo-a", "folder": str(proj_a_dir)}),
                    "proj-b": SimpleNamespace(id="proj-b", kind="folder", row={"kind": "folder", "title": "folder · repo-b", "folder": str(proj_b_dir)}),
                }
                life = Life(ident, tasks=lambda row: _DummyTasks())
                life.places = places
                chat_a = life.chats.new("Chat A")
                life.chats.update(chat_a, place="proj-a")
                chat_b = life.chats.new("Chat B")
                life.chats.update(chat_b, place="proj-b")
                fake_server = SimpleNamespace(background={"agent": SimpleNamespace(life=lambda name: life, lives={"default": life})})

                # 1. Validation is enforced through Identity (ENTRY_CHARS cannot be bypassed via API).
                with self.assertRaisesRegex(ValueError, str(ENTRY_CHARS)):
                    rules(fake_server, {
                        "identity": "default", "chat": chat_a, "scope": "memory", "mem_scope": "project",
                        "file": "too-big.md", "text": "x" * (ENTRY_CHARS + 5),
                    })

                # 2. Create project memory via API, inspect stats, archive it, verify @memory: scoping & archive lookup, then restore.
                rules(fake_server, {
                    "identity": "default", "chat": chat_a, "scope": "memory", "mem_scope": "project",
                    "file": "alpha-note.md", "text": "---\nkey: \"Alpha Note\"\nscope: \"project\"\n---\nAlpha secret detail\n",
                })
                got_a = rules(fake_server, {"identity": "default", "chat": chat_a})
                self.assertEqual(got_a["place"], "proj-a")
                self.assertEqual(got_a["place_title"], "repo-a")
                self.assertGreater(got_a["memory_stats"]["hot_chars"], 0)
                active_a = [f for f in got_a["files"] if f["scope"] == "memory"]
                self.assertEqual(len(active_a), 1)
                self.assertEqual(active_a[0]["mem_scope"], "project")
                self.assertEqual(active_a[0]["place"], "proj-a")

                # @memory: resolves inside Chat A, refused inside Chat B!
                self.assertIn("Alpha secret detail", life.resolve_mentions(chat_a, "Check @memory:alpha-note.md"))
                self.assertEqual(life.resolve_mentions(chat_b, "Check @memory:alpha-note.md"), "")

                # Archive via API -> moves to memory_archive, still resolvable in Chat A, still blocked in Chat B.
                rules(fake_server, {"identity": "default", "chat": chat_a, "scope": "memory", "file": "alpha-note.md", "action": "archive"})
                got_arch = rules(fake_server, {"identity": "default", "chat": chat_a})
                self.assertEqual([f for f in got_arch["files"] if f["scope"] == "memory"], [])
                arch_items = [f for f in got_arch["files"] if f["scope"] == "memory_archive"]
                self.assertEqual(len(arch_items), 1)
                self.assertIn("Alpha secret detail", life.resolve_mentions(chat_a, "Check @memory:archive/alpha-note.md"))
                self.assertEqual(life.resolve_mentions(chat_b, "Check @memory:archive/alpha-note.md"), "")

                # Restore via API -> returns to active memory.
                rules(fake_server, {"identity": "default", "chat": chat_a, "scope": "memory_archive", "file": "alpha-note.md", "action": "restore"})
                got_rest = rules(fake_server, {"identity": "default", "chat": chat_a})
                self.assertEqual(len([f for f in got_rest["files"] if f["scope"] == "memory"]), 1)
                self.assertEqual([f for f in got_rest["files"] if f["scope"] == "memory_archive"], [])
