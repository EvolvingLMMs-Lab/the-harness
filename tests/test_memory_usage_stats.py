"""Memory usage records: when each entry was last really used, so a reviewer cleaning hot and
scoped memory can tell a stale entry from a live one.

A use is recorded when a Behavior Tree branch mounts the entry into a real turn (not a preview)
or when a memory search returns it; at most once an hour per entry. Review payloads then show
`age_days` (since last written), `idle_days` (since last used, None when unrecorded) and `uses`.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness_agent.places.chats import Chats
from harness_agent.runtime.life import MAIN, Life
from harness_agent.memory.state import (
    MEMORY_USE_THROTTLE,
    Identity,
    least_recently_used_first,
    memory_full_table,
    memory_use_view,
)


def _file_of(identity: Identity, key: str) -> str:
    for row in identity._all_entries(archived=False):
        if row["key"] == key:
            return row["file"]
    raise AssertionError(f"no entry {key!r}")


class MemoryUsageRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.identity = Identity("default", root=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _remember(self, key, text, scope="global"):
        rev = self.identity.memory(private=True)["revision"]
        self.identity.remember(key, text, source=MAIN, expected=rev, scope=scope)

    def test_record_is_throttled_to_once_an_hour(self):
        self._remember("tone", "Reply in short Chinese sentences")
        f = _file_of(self.identity, "tone")
        self.assertEqual(self.identity.record_memory_use([f], via="recall", now=1000.0), 1)
        self.assertEqual(self.identity.record_memory_use([f], via="recall", now=1000.0 + 60), 0)
        later = 1000.0 + MEMORY_USE_THROTTLE
        self.assertEqual(self.identity.record_memory_use([f], via="inject", now=later), 1)
        rec = self.identity.memory_usage()["entries"][f]
        self.assertEqual(rec["uses"], 2)
        self.assertEqual(rec["last_used"], later)
        self.assertEqual(rec["last_via"], "inject")
        self.assertEqual(self.identity.memory_usage()["since"], 1000.0)

    def test_recall_records_only_when_asked_and_only_active_hits(self):
        self._remember("build-cmd", "The build command is make ci")
        self._remember("tone", "Reply in short Chinese sentences")
        f_build, f_tone = _file_of(self.identity, "build-cmd"), _file_of(self.identity, "tone")
        hits = self.identity.recall("build command", chat=MAIN, private=True)
        self.assertTrue(hits and hits[0]["key"] == "build-cmd")
        self.assertNotIn("_file", hits[0])
        self.assertEqual(self.identity.memory_usage()["entries"], {})
        self.identity.recall("build command", chat=MAIN, private=True, record_use=True)
        used = self.identity.memory_usage()["entries"]
        self.assertIn(f_build, used)
        self.assertNotIn(f_tone, used)
        self.assertEqual(used[f_build]["last_via"], "recall")

    def test_view_marks_always_hot_rows(self):
        now = 10 * 86400.0
        usage = {"since": now - 86400.0, "entries": {}}
        for scope, loaded in (("private", "always_hot"), ("project", "always_hot"), ("chat", "always_hot"),
                              ("scoped", "on_demand")):
            self.assertEqual(memory_use_view({"file": "a.md", "scope": scope}, usage, now)["loaded"], loaded, scope)
        self.assertNotIn("loaded", memory_use_view({"file": "a.md"}, usage, now))

    def test_table_drops_a_group_title_with_no_room_left(self):
        rows = [{"key": f"note-{i}", "scope": "scoped", "file": f"n{i}.md", "text": "n" * (10 + i)} for i in range(3)]
        rows.append({"key": "tone", "scope": "private", "file": "t.md", "text": "t" * 5})
        usage = {"since": 0.0, "entries": {}}
        full = memory_full_table(rows, usage, 86400.0, limit=3).splitlines()
        self.assertNotIn("always in context, largest first:", full)
        self.assertEqual(full[-1], "... and 1 more")
        self.assertEqual(sum(ln.startswith("- ") for ln in full), 3)
        roomy = memory_full_table(rows, usage, 86400.0, limit=4).splitlines()
        self.assertEqual(roomy[-2:], ["always in context, largest first:",
                                      "- tone [global] 5 chars, written ?, always in context"])

    def test_always_hot_group_is_largest_first_within_the_remaining_limit(self):
        rows = [{"key": f"note-{i}", "scope": "scoped", "file": f"n{i}.md", "text": "n" * 10} for i in range(2)]
        rows += [{"key": "small", "scope": "private", "file": "s.md", "text": "s" * 50},
                 {"key": "big", "scope": "private", "file": "b.md", "text": "b" * 400}]
        usage = {"since": 0.0, "entries": {"b.md": {"last_used": 86400.0, "uses": 2}}}
        def hot_keys(limit):
            body = memory_full_table(rows, usage, 2 * 86400.0, limit=limit).splitlines()
            start = body.index("always in context, largest first:")
            return [ln.split()[1] for ln in body[start + 1:] if ln.startswith("- ")], body[-1]
        self.assertEqual(hot_keys(20), (["big", "small"], "- small [global] 50 chars, written ?, always in context"))
        self.assertEqual(hot_keys(3), (["big"], "... and 1 more"))

    def test_view_tells_unrecorded_from_idle(self):
        now = 10 * 86400.0
        row = {"file": "a.md", "updated": now - 3 * 86400.0}
        self.assertEqual(memory_use_view(row, {"since": None, "entries": {}}, now),
                         {"age_days": 3.0, "idle_days": None, "uses": 0, "unused_since_days": None})
        usage = {"since": now - 2 * 86400.0, "entries": {"a.md": {"last_used": now - 86400.0, "uses": 4}}}
        self.assertEqual(memory_use_view(row, usage, now), {"age_days": 3.0, "idle_days": 1.0, "uses": 4})
        self.assertEqual(memory_use_view({"file": "b.md"}, usage, now),
                         {"idle_days": None, "uses": 0, "unused_since_days": 2.0})


class LeastRecentlyUsedOrderTests(unittest.TestCase):
    def test_idle_then_size_then_key(self):
        rows = [
            {"key": "b", "idle_days": 0.5, "chars": 10},
            {"key": "c", "idle_days": 2.0, "chars": 10},
            {"key": "a", "idle_days": None, "chars": 5},
            {"key": "e", "idle_days": 2.0, "chars": 30},
            {"key": "d", "idle_days": 0.5, "chars": 10},
        ]
        self.assertEqual([r["key"] for r in least_recently_used_first(rows)], ["a", "e", "c", "b", "d"])


class MemoryUsageInjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env_home = str(root / "home")
        self._env = mock.patch.dict(os.environ, {"HARNESS_HOME": env_home, "HARNESS_DATA": env_home})
        self._env.start()
        self.identity = Identity("default", create=True)
        self.chats = Chats(self.identity)
        self.life = Life(self.identity)
        self.life.model_factory = lambda *a, **kw: SimpleNamespace(model="test-model", backend="openai")
        self.life.chats = self.chats
        rev = self.identity.memory(private=True)["revision"]
        self.identity.remember("blog-style", "Big type, light ground, five colours.", source=MAIN,
                               expected=rev, scope="scoped")
        self.identity.remember("unmounted", "Nobody mounts this one.", source=MAIN,
                               expected=rev + 1, scope="scoped")
        self.life.tree.evolve(authority="own", op="add", name="anim_rules", parent="context_assembly",
                              order=900.0, kind="leaf", when={"action": "draw_films"},
                              do={"inject": {"memory": ["blog-style"]}}, about="test inject")

    def tearDown(self):
        for closer in (self.life.close, self.chats.close):
            try:
                closer()
            except Exception:
                pass
        self._env.stop()
        self.tmp.cleanup()

    def test_real_turn_records_mount_and_preview_does_not(self):
        f = _file_of(self.identity, "blog-style")
        preview = self.life.assemble_context(MAIN, {"name": "draw_films", "verb": "draw_films"})
        self.assertIn("Big type", preview["rendered"])
        self.assertEqual(self.identity.memory_usage()["entries"], {})
        real = self.life.assemble_context(MAIN, {"name": "draw_films", "verb": "draw_films"}, record_use=True)
        self.assertIn("Big type", real["rendered"])
        used = self.identity.memory_usage()["entries"]
        self.assertEqual(set(used), {f})
        self.assertEqual(used[f]["last_via"], "inject")

    def test_review_payload_carries_age_and_use(self):
        self.life.assemble_context(MAIN, {"name": "draw_films", "verb": "draw_films"}, record_use=True)
        _, scoped = self.life.learning._known_memories(chat=MAIN, private=True)
        by_key = {r["key"]: r for r in scoped}
        self.assertEqual(by_key["blog-style"]["uses"], 1)
        self.assertIsNotNone(by_key["blog-style"]["idle_days"])
        self.assertIsNone(by_key["unmounted"]["idle_days"])
        self.assertIn("age_days", by_key["unmounted"])
        self.assertIn("chars", by_key["unmounted"])
        self.assertEqual({by_key[k]["loaded"] for k in ("blog-style", "unmounted")}, {"on_demand"})

    def _remember_scoped(self, key, text):
        rev = self.identity.memory(private=True)["revision"]
        self.identity.remember(key, text, source=MAIN, expected=rev, scope="scoped")

    def test_review_payload_lists_least_recently_used_first(self):
        self.life.assemble_context(MAIN, {"name": "draw_films", "verb": "draw_films"}, record_use=True)
        self._remember_scoped("zz-never-long", "A much longer note that nobody has used yet at all.")
        self._remember_scoped("kk-tie", "Twenty three chars here")
        self._remember_scoped("aa-never-short", "x")
        _, scoped = self.life.learning._known_memories(chat=MAIN, private=True)
        self.assertEqual(len("Twenty three chars here"), len("Nobody mounts this one."))
        self.assertEqual([r["key"] for r in scoped],
                         ["zz-never-long", "kk-tie", "unmounted", "aa-never-short", "blog-style"])

    def test_review_payload_keeps_the_coldest_entry_when_capped(self):
        for i in range(41):
            self._remember_scoped(f"a{i:02d}", f"used note {i}")
        self._remember_scoped("zzz-cold", "never used")
        files = [r["file"] for r in self.identity._all_entries(archived=False)
                 if r.get("scope") == "scoped" and r["key"].startswith("a")]
        self.identity.record_memory_use(files, via="recall")
        _, scoped = self.life.learning._known_memories(chat=MAIN, private=True)
        self.assertEqual(len(scoped), 40)
        self.assertEqual({r["key"] for r in scoped[:3]}, {"blog-style", "unmounted", "zzz-cold"})

    def test_same_key_in_two_chats_keeps_its_own_use(self):
        for chat in ("room-a", "room-b"):
            rev = self.identity.memory(private=True)["revision"]
            self.identity.remember("standup", f"notes for {chat}", source=chat, expected=rev,
                                   scope="chat", chat=chat)
        files = {r["chat"]: r["file"] for r in self.identity._all_entries(archived=False)
                 if r["key"] == "standup"}
        self.assertEqual(len(set(files.values())), 2)
        self.identity.record_memory_use([files["room-a"]], via="recall")
        for chat, used in (("room-a", True), ("room-b", False)):
            hot, _ = self.life.learning._known_memories(chat=chat, private=False)
            row = next(r for r in hot if r["key"] == "standup")
            self.assertEqual(row["idle_days"] is not None, used, chat)
            self.assertEqual(row["loaded"], "always_hot", chat)


class MemoryFullTableTests(unittest.TestCase):
    """A write refused because the store is full lists what the writer may see, least recently
    used first, so the entry to merge or forget can be chosen where the write failed."""

    def setUp(self):
        from harness.runtime.decision.model import USAGE, ChatReply
        from harness_agent.runtime.session import Session

        self.tmp = tempfile.TemporaryDirectory()
        self.ident = Identity("default", root=self.tmp.name)
        self.chats = Chats(self.ident)

        class _Stub:
            model = "stub-offline"

            def complete(self, system, messages, **_kw):
                return ChatReply(text="ok", usage=dict(USAGE))

        self.sessions = []

        def make(session, place=None):
            s = Session(self.ident, _Stub(), session=session, chats=self.chats, place=place)
            self.sessions.append(s)
            return s

        self.make = make
        rev = self.ident.memory(private=True)["revision"]
        self.ident.remember("secret-plan", "x" * 300, source=MAIN, expected=rev, scope="global",
                            visibility="private")
        rev = self.ident.memory(private=True)["revision"]
        self.ident.remember("tone", "y" * 300, source=MAIN, expected=rev, scope="global")
        self.ident.record_memory_use([_file_of(self.ident, "tone")], via="recall")

    def tearDown(self):
        for s in self.sessions:
            try:
                s.close()
            except Exception:
                pass
        try:
            self.chats.close()
        except Exception:
            pass
        self.tmp.cleanup()

    def _refused(self, sess):
        from harness_agent.memory.state import MemoryFullError

        # Whole-store 64KB cap is removed in Phase 1a; verify Session still formats the L4-safe
        # MemoryFullError table if an underlying storage/quota guard raises MemoryFullError.
        err = MemoryFullError(
            "memory capacity reached; consolidate or forget an entry",
            used=720,
            limit=700,
        )
        with mock.patch.object(self.ident, "remember", side_effect=err):
            with self.assertRaises(MemoryFullError) as ctx:
                sess.remember("new-fact", text="z" * 300, scope="global")
        return str(ctx.exception)

    def test_private_chat_sees_every_entry_unused_first(self):
        msg = self._refused(self.make(MAIN))
        self.assertTrue(msg.startswith("memory capacity reached"))
        lines = [ln for ln in msg.splitlines() if ln.startswith("- ")]
        self.assertEqual([ln.split()[1] for ln in lines], ["secret-plan", "tone"])
        self.assertIn("always in context", lines[0])
        self.assertIn("last recalled 0.0d ago, 1x", lines[1])
        self.assertIn("300 chars", lines[1])
        self.assertNotIn("stale", msg.lower())
        self.assertRegex(msg, r"limit hit: whole memory store, \d+/700 JSON chars")

    def test_always_hot_entries_are_listed_apart_from_unused_on_demand_ones(self):
        rev = self.ident.memory(private=True)["revision"]
        self.ident.remember("old-gotcha", "g" * 100, source=MAIN, expected=rev, scope="scoped")
        rev = self.ident.memory(private=True)["revision"]
        self.ident.remember("used-gotcha", "u" * 50, source=MAIN, expected=rev, scope="scoped")
        self.ident.record_memory_use([_file_of(self.ident, "used-gotcha")], via="inject")
        msg = self._refused(self.make(MAIN))
        body = msg.splitlines()
        on_demand = body.index("loaded on demand, least recently used first:")
        always = body.index("always in context, largest first:")
        self.assertLess(on_demand, always)
        self.assertEqual([ln.split()[1] for ln in body[on_demand + 1:always]], ["old-gotcha", "used-gotcha"])
        self.assertRegex(body[on_demand + 1], r"no use recorded in \d+\.\dd of records$")
        self.assertIn("last used 0.0d ago, 1x", body[on_demand + 2])
        hot = [ln for ln in body[always + 1:] if ln.startswith("- ")]
        self.assertEqual(sorted(ln.split()[1] for ln in hot), ["secret-plan", "tone"])
        self.assertFalse(any("no use recorded" in ln for ln in hot), hot)

    def test_shared_room_does_not_list_private_entries(self):
        room = self.make("place-commons-room-lounge",
                         place={"id": "commons", "title": "Commons", "verbs": {}, "others": True})
        msg = self._refused(room)
        self.assertIn("- tone [global]", msg)
        self.assertNotIn("secret-plan", msg)
        self.assertIn("including entries not visible here", msg)
        self.assertNotRegex(msg, r"\d+/700")

if __name__ == "__main__":
    unittest.main()
