"""Regression and contract tests for Agent Automaton Alignment PR 2:
  1. Hot-memory BT Context Provider (`hot_memory` + `hot_memory_context` soft seed node):
     - Default tree includes bounded hot memory (private + L4-filtered shared) without duplication.
     - Disabling or removing `hot_memory_context` omits the hot memory block, clears hot dedup
       addresses so BT-injected memory refs still render, and never resurrects on reload.
     - Pre-upgrade trees migrate `hot_memory_context` once; place/action conditions selectively
       suppress hot memory.
  2. Anti-truncation & secondary implicit hard caps:
     - `Learning.notes()` appends an explicit overflow line when > 60 skills exist.
     - ACP `submit_quiet_dream` + `dream_only` event surface total/omitted memory counts and notice.
     - `TaskRun` host tool output truncation appends an explicit truncation notice within 48,000 chars.
     - `ExperienceStream` archives trimmed rows losslessly (secret-scrubbed) to `experience-archive.jsonl`
       and `life__inspect_evidence` can retrieve archived experience entries in private chats.
  3. Action-result feedback loop closure (`skill.completed`):
     - Completed program skills emit internal `skill.completed` (`scope='internal'`, `own=False`).
     - Default tree produces 0 unsolicited LLM wakes (`unhandled_world` ignores `scope='internal'`).
     - Custom BT rules on `skill.completed` chain 0-LLM skills or wake reactively with bounded chain depth.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest import TestCase, mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import helpers  # noqa: F401, E402
from harness.runtime.decision.model import USAGE, ChatReply  # noqa: E402
from harness.runtime.task.run import TaskRun  # noqa: E402
from harness_agent.places.chats import MAIN  # noqa: E402
from harness_agent.places.commons import CommonsSpace  # noqa: E402
from harness_agent.memory.experience import ExperienceStream, REDACTED_SECRET  # noqa: E402
from harness_agent.runtime.life import Life  # noqa: E402
from harness_agent.tree.reactions import CONTEXT_PROVIDERS, PRIVATE_CONTEXT_PROVIDERS, Tree  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402
from harness_agent.tree.tree_git import BUILTIN_NODE_LABELS, SEED_NODE_NAMES, T_MIN_NODES  # noqa: E402


def _wait(pred, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = pred()
        if val:
            return val
        time.sleep(0.02)
    raise AssertionError("timed out waiting for condition")


class _StubChat:
    model = "stub-offline"

    def __init__(self, reply: str = "<done>ok</done>"):
        self.reply = reply
        self.calls: list[tuple] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **_kw):
        with self._lock:
            self.calls.append((system, messages))
        return ChatReply(text=self.reply, usage=dict(USAGE))


class AgentAutomatonProvidersAndCapsTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.root / "home"),
                "HARNESS_DATA": str(self.root / "data"),
            },
        )
        self.env.start()
        self._closables: list = []

    def tearDown(self):
        for fn in reversed(self._closables):
            try:
                fn()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def _make_life(self, name: str = "aa-p2", chat: _StubChat | None = None, *, start: bool = False):
        ident = Identity(name)
        ident.set_setting("proactive", "on")
        ident.set_setting("daily_budget", 0.0)
        stub = chat or _StubChat()
        commons = CommonsSpace(self.root / f"commons-{name}")
        commons.start()
        self._closables.append(commons.close)
        life = Life(
            ident,
            model=lambda *_a, **_k: stub,
            orient_on_start=False,
            commons_space=commons,
        )
        if start:
            life.start()
        life.attach_commons(commons)
        self._closables.append(life.close)
        return life, ident, stub, commons

    # ── 1. Hot-memory BT Context Provider ───────────────────────────────────

    def test_01_hot_memory_default_tree_includes_hot_slice_and_enforces_l4_shared_isolation(self):
        self.assertIn("hot_memory", CONTEXT_PROVIDERS)
        self.assertNotIn("hot_memory", PRIVATE_CONTEXT_PROVIDERS)
        self.assertIn("hot_memory_context", SEED_NODE_NAMES)
        self.assertIn("hot_memory_context", BUILTIN_NODE_LABELS)
        self.assertTrue(any(n["name"] == "hot_memory_context" for n in T_MIN_NODES))

        life, ident, _, _ = self._make_life("hm-default")
        node = life.tree.node("hot_memory_context")
        self.assertIsNotNone(node)
        self.assertEqual(node["parent"], "context_assembly")
        self.assertEqual(node["invariant"], "soft")
        self.assertEqual(node["do"], {"inject": {"providers": ["hot_memory"]}})

        rev = ident.memory()["revision"]
        ident.remember("public_fact", "Project uses Python 3.11", source=MAIN, expected=rev, scope="private", visibility="shared")
        rev = ident.memory()["revision"]
        ident.remember(
            "secret_fact",
            "Private diary detail",
            source=MAIN,
            expected=rev,
            scope="private",
            visibility="private",
            outline="owner note",
            sealed_payload="TOP_SECRET_ALPHA_999",
        )

        # Private chat renders both public and private hot memory once (not duplicated by provider).
        priv_sess = life._session(MAIN)
        priv_sess._current_action = {"name": "respond", "verb": "respond"}
        priv_ctx = priv_sess._turn_context()
        self.assertEqual(priv_ctx.count("Remembered facts (bounded hot slice"), 1)
        self.assertIn("Project uses Python 3.11", priv_ctx)
        self.assertIn("Private diary detail", priv_ctx)

        # Shared room renders ONLY shared hot memory; L4 isolation blocks private/sealed entries.
        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        shared_sess = life._session(room_chat)
        shared_sess._current_action = {"name": "respond", "verb": "respond"}
        shared_ctx = shared_sess._turn_context()
        self.assertEqual(shared_ctx.count("Remembered facts (bounded hot slice"), 1)
        self.assertIn("Project uses Python 3.11", shared_ctx)
        self.assertNotIn("Private diary detail", shared_ctx)
        self.assertNotIn("TOP_SECRET_ALPHA_999", shared_ctx)

    def test_02_disable_and_remove_hot_memory_context_omits_hot_slice_stops_dedup_and_no_resurrection(self):
        life, ident, _, _ = self._make_life("hm-toggle")
        rev = ident.memory()["revision"]
        ident.remember("repo_fact", "Repository root is harness-policy", source=MAIN, expected=rev, scope="private")

        # Add a custom BT node explicitly injecting the same global hot memory ref.
        life.tree.add(
            "mount_repo_fact",
            when={"action": "respond"},
            do={"inject": {"memory": ["global:repo_fact"]}},
            under="context_assembly",
            about="explicitly mount repo_fact",
        )

        sess = life._session(MAIN)
        sess._current_action = {"name": "respond", "verb": "respond"}

        # Enabled: hot slice is present, and BT pointer is deduplicated against it.
        ctx_on = sess._turn_context()
        self.assertIn("Remembered facts (bounded hot slice", ctx_on)
        self.assertEqual(ctx_on.count("Repository root is harness-policy"), 1)

        # Disabled: hot slice is omitted AND BT pointer is NOT deduplicated, so it renders!
        life.tree.enable("hot_memory_context", False)
        self.assertFalse(life._hot_memory_enabled_by_tree(MAIN, job_kind="owner"))
        sess._turn_injected_nodes.clear()
        ctx_off = sess._turn_context()
        self.assertNotIn("Remembered facts (bounded hot slice", ctx_off)
        self.assertIn("Repository root is harness-policy", ctx_off)
        self.assertIn("[global:repo_fact | via mount_repo_fact]", ctx_off)

        # Direct assemble_context() without explicit hot_memory_addresses also honors disabled provider.
        direct_asm = life.assemble_context(MAIN, {"name": "respond", "verb": "respond"}, record_use=False)
        self.assertIn("Repository root is harness-policy", direct_asm["rendered"])
        self.assertEqual(direct_asm.get("deduped_hot_keys") or [], [])

        # Re-enable, then explicitly remove `hot_memory_context` via tree_evolve -> omitted & no resurrection.
        life.tree.enable("hot_memory_context", True)
        self.assertTrue(life._hot_memory_enabled_by_tree(MAIN, job_kind="owner"))
        life.tree.remove("hot_memory_context")
        self.assertIsNone(life.tree.node("hot_memory_context"))
        self.assertTrue(life.tree.was_explicitly_removed("hot_memory_context"))
        self.assertTrue(life._tree_manages_hot_memory_provider())
        self.assertFalse(life._hot_memory_enabled_by_tree(MAIN, job_kind="owner"))

        sess._turn_injected_nodes.clear()
        ctx_removed = sess._turn_context()
        self.assertNotIn("Remembered facts (bounded hot slice", ctx_removed)
        self.assertIn("Repository root is harness-policy", ctx_removed)

        # Reloading Tree from disk must NOT resurrect explicitly removed `hot_memory_context`.
        reloaded = Tree(ident)
        self.assertIsNone(reloaded.node("hot_memory_context"))
        self.assertTrue(reloaded.was_explicitly_removed("hot_memory_context"))

    def test_03_pre_upgrade_tree_migrates_hot_memory_context_once_and_respects_condition_edits(self):
        # Build a clean identity, remove hot_memory_context AND wipe its git history to simulate
        # a genuine pre-upgrade tree that never had `hot_memory_context`.
        ident = Identity("hm-migrate")
        ident.directory.mkdir(parents=True, exist_ok=True)
        tree_dir = ident.directory / "tree"
        tree = Tree(ident)
        self.assertIsNotNone(tree.node("hot_memory_context"))
        # Simulate pre-upgrade repo without git history for hot_memory_context.
        from harness_agent.memory.state import rmtree_force
        from harness_agent.tree.tree_git import _run_git
        hm_file = tree_dir / "nodes" / "hot_memory_context.json"
        hm_file.unlink()
        rmtree_force(tree_dir / ".git")
        _run_git(tree_dir, "init", "-q", "-b", "main")
        _run_git(tree_dir, "config", "core.autocrlf", "false")
        _run_git(tree_dir, "add", "manifest.json", "nodes")
        _run_git(tree_dir, "commit", "-q", "-m", "pre-upgrade snapshot without hot_memory_context")

        # Reloading Tree migrates `hot_memory_context` into `context_assembly`.
        migrated = Tree(ident)
        self.assertIsNotNone(migrated.node("hot_memory_context"))
        self.assertEqual(migrated.node("hot_memory_context")["parent"], "context_assembly")

        # Conditional suppression by place and by action.
        life, _, _, _ = self._make_life("hm-cond")
        proj_dir = self.root / "muted_place_dir"
        proj_dir.mkdir()
        life.connect("folder", id="muted-place", folder=str(proj_dir), proactive="off")
        rev = life.identity.memory()["revision"]
        life.identity.remember("global_note", "Hello hot slice", source=MAIN, expected=rev, scope="private")

        life.tree.edit(
            "hot_memory_context",
            when={
                "all": [
                    {"action": ["respond"]},
                    {"not": {"fact": "chat_place", "is": "muted-place"}},
                ]
            },
        )
        # Main chat on owner turn -> enabled
        self.assertTrue(life._hot_memory_enabled_by_tree(MAIN, job_kind="owner"))
        # Main chat on wake turn -> suppressed (action='wake' not in ['respond'])
        self.assertFalse(life._hot_memory_enabled_by_tree(MAIN, job_kind="wake"))
        # Place chat for muted-place on owner turn -> suppressed
        place_chat = "place-muted-place"
        life.chats.ensure(place_chat, kind="place", title="muted-place", place="muted-place")
        self.assertFalse(life._hot_memory_enabled_by_tree(place_chat, job_kind="owner"))
        psess = life._session(place_chat)
        psess._current_action = {"name": "respond", "verb": "respond"}
        self.assertNotIn("Remembered facts (bounded hot slice", psess._turn_context())

    # ── 2. Anti-Truncation & Secondary Implicit Hard Caps ───────────────────

    def test_04_learning_notes_overflow_notice_past_60_skills(self):
        life, ident, _, _ = self._make_life("skills-overflow")
        skills_root = life.learning.skills_root
        skills_root.mkdir(parents=True, exist_ok=True)
        for i in range(65):
            sdir = skills_root / f"skill_{i:02d}"
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SKILL.md").write_text(
                f"---\nname: skill_{i:02d}\ndescription: Desc {i:02d}\n---\nDo thing {i:02d}.\n",
                encoding="utf-8",
            )
        notes = life.learning.notes(MAIN, native_agent=True)
        self.assertIn("- skill_00: Desc 00", notes)
        self.assertIn("- skill_59: Desc 59", notes)
        self.assertNotIn("- skill_60: Desc 60", notes)
        self.assertIn("... (+5 more skills omitted from summary; inspect via life__state or workspace library)", notes)

    def test_05_acp_dream_payload_surfaces_omitted_memory_counts_and_notice(self):
        life, ident, _, _ = self._make_life("acp-dream-omitted")
        for i in range(45):
            rev = ident.memory()["revision"]
            ident.remember(f"hot_{i:02d}", f"Hot value {i:02d}", source=MAIN, expected=rev, scope="private")
        for i in range(34):
            rev = ident.memory()["revision"]
            ident.remember(f"scoped_{i:02d}", f"Scoped value {i:02d}", source=MAIN, expected=rev, scope="scoped")

        submitted: list = []

        def _capture_submit(job, persist=True):
            submitted.append(job)
            life.queues.setdefault(job.chat, []).append(job)

        with mock.patch.object(life.learning, "_uses_acp_backend", return_value=True):
            with mock.patch.object(life, "_submit", side_effect=_capture_submit):
                res = life.learning.dream()
        self.assertTrue(res.get("acp_dream_scheduled"), res)

        self.assertEqual(len(submitted), 1)
        job = submitted[0]
        self.assertEqual(len(job.data["hot_memories"]), 40)
        self.assertEqual(job.data["hot_memories_total"], 45)
        self.assertEqual(job.data["hot_memories_omitted"], 5)
        self.assertEqual(len(job.data["scoped_memories"]), 30)
        self.assertEqual(job.data["scoped_memories_total"], 34)
        self.assertEqual(job.data["scoped_memories_omitted"], 4)

        captured_events: list[dict] = []
        sess = life._session(MAIN)

        def _fake_wake(why, recent, summary=None, extra_context=None, silent_only=False):
            captured_events.extend(recent or ())
            return None

        with mock.patch.object(sess, "wake", side_effect=_fake_wake):
            life._run(MAIN, job)

        self.assertEqual(len(captured_events), 1)
        data = captured_events[0]["data"]
        self.assertEqual(data.get("hot_memories_total"), 45)
        self.assertEqual(data.get("hot_memories_omitted"), 5)
        self.assertEqual(data.get("scoped_memories_total"), 34)
        self.assertEqual(data.get("scoped_memories_omitted"), 4)
        self.assertIn("life__recall(op='list'", data.get("memory_slice_notice", ""))

    def test_06_host_tool_output_truncation_appends_explicit_notice_within_limit(self):
        short = "hello world"
        self.assertEqual(TaskRun._truncate_host_tool_output(short, 48000), short)

        big = "A" * 60000
        out = TaskRun._truncate_host_tool_output(big, 48000)
        self.assertLessEqual(len(out), 48000)
        self.assertIn("... [truncated: showing ", out)
        self.assertIn("of 60000 chars; narrow query or paginate]", out)
        self.assertTrue(out.startswith("A" * 47000))

        # Tight limit boundary check
        small_out = TaskRun._truncate_host_tool_output("X" * 500, 120)
        self.assertLessEqual(len(small_out), 120)
        self.assertIn("[truncated: showing ", small_out)
        self.assertIn("of 500 chars", small_out)

    def test_07_experience_stream_archives_trimmed_rows_losslessly_and_inspect_evidence_finds_them(self):
        stream_dir = self.root / "exp-arch"
        stream = ExperienceStream(stream_dir, max_entries=5, dedupe_window_seconds=0.0)
        secret_tok = "sk-proj-1234567890abcdefghijklmnopqrstuvwxyz"
        recorded: list[dict] = []
        for i in range(8):
            text = f"event {i} secret={secret_tok}" if i == 0 else f"event {i}"
            row = stream.append(
                chat=f"chat-{i}",
                place=f"place-{i}",
                speaker="owner",
                speaker_role="owner",
                trust="private_owner",
                text=text,
                timestamp=1_800_000_000.0 + i,
            )
            self.assertIsNotNone(row)
            recorded.append(row)

        # Hot window strictly obeys max_entries == 5
        hot = stream.entries()
        self.assertEqual(len(hot), 5)
        self.assertEqual([r["seq"] for r in hot], [4, 5, 6, 7, 8])

        # Trimmed rows 1..3 are preserved losslessly and secret-scrubbed in experience-archive.jsonl
        self.assertTrue(stream.archive_path.is_file())
        archived = stream.archived_entries()
        self.assertEqual([r["seq"] for r in archived], [1, 2, 3])
        raw_archive_text = stream.archive_path.read_text(encoding="utf-8")
        self.assertNotIn(secret_tok, raw_archive_text)
        self.assertIn(REDACTED_SECRET, archived[0]["text"])

        # Wire into a Life instance and verify life__inspect_evidence finds archived entries in private chat
        # while staying L4-denied in shared rooms.
        life, _, _, _ = self._make_life("exp-inspect")
        life.experience = stream
        res_priv = life.inspect_evidence(MAIN, {"ref_id": "experience:1"})
        self.assertTrue(res_priv.get("ok"), res_priv)
        self.assertTrue(res_priv.get("archived"), res_priv)
        self.assertEqual(res_priv["entry"]["seq"], 1)

        room_chat = "place-commons-room-lounge"
        life.chats.ensure(room_chat, kind="place", title="Commons · lounge", place="commons", thing="room:lounge")
        res_shared = life.inspect_evidence(room_chat, {"ref_id": "experience:1"})
        self.assertIn("error", res_shared)
        self.assertNotIn("entry", res_shared)

    # ── 3. Action-Result Event Feedback Loop Closure (`skill.completed`) ────

    def test_08_skill_completed_internal_event_causes_zero_default_wakes_and_chains_custom_bt_rule(self):
        chat = _StubChat("<done>woke on skill</done>")
        life, ident, _, _ = self._make_life("skill-completed", chat=chat, start=True)

        # Disable unrelated background nodes so any LLM call is strictly attributable to our test.
        for n in ("active_idle", "quiet_review", "dreaming", "thought_momentum"):
            if life.tree.node(n):
                life.tree.enable(n, False)

        marker_path = ident.workspace_dir() / "chained_marker.txt"
        marker_lit = json.dumps(str(marker_path))

        # Learn two verified program skills: producer_skill & consumer_skill.
        res1 = life.learning.learn_skill(
            MAIN,
            {
                "name": "producer_skill",
                "description": "Emits stage 1 done",
                "code": 'def main(event=None, **args):\n    return {"stage": 1, "ok": True}\n',
                "test": 'assert main()["stage"] == 1\n',
            },
        )
        self.assertEqual(res1.get("learned"), "producer_skill", res1)

        res2 = life.learning.learn_skill(
            MAIN,
            {
                "name": "consumer_skill",
                "description": "Writes marker when chained from producer_skill",
                "code": (
                    "from pathlib import Path\n"
                    f"MARKER_STR = {marker_lit}\n"
                    "def main(event=None, **args):\n"
                    "    marker = Path(MARKER_STR)\n"
                    "    marker.parent.mkdir(parents=True, exist_ok=True)\n"
                    '    src = ((event or {}).get("data") or {}).get("skill") or "direct"\n'
                    '    marker.write_text(f"chained:{src}", encoding="utf-8")\n'
                    '    return {"stage": 2, "source": src}\n'
                ),
                "test": (
                    "out = main({'data': {'skill': 'selftest'}})\n"
                    "assert out['stage'] == 2\n"
                ),
            },
        )
        self.assertEqual(res2.get("learned"), "consumer_skill", res2)
        if marker_path.exists():
            marker_path.unlink()

        # Part A: On default tree, running producer_skill emits internal `skill.completed`,
        # causing ZERO unsolicited LLM wakes (`unhandled_world` only matches scope='world').
        out1 = life.run_skill(MAIN, "producer_skill", {}, {}, {"manual": True})
        self.assertEqual(out1.get("end"), "done", out1)
        time.sleep(0.25)
        self.assertEqual(len(chat.calls), 0, "skill.completed must cause 0 LLM wakes on default tree")
        self.assertFalse(marker_path.exists())

        # Part B: Add a custom 0-LLM BT rule chaining producer_skill -> consumer_skill.
        life.tree.add(
            "chain_producer_to_consumer",
            when={"event": "skill.completed", "match": {"skill": "producer_skill"}},
            do={"skill": "consumer_skill"},
            under="paced_own",
            before="unhandled_world",
            about="producer_skill completed -> run consumer_skill at 0 LLM cost",
        )
        out2 = life.run_skill(MAIN, "producer_skill", {}, {}, {"manual": True})
        self.assertEqual(out2.get("end"), "done", out2)
        _wait(lambda: marker_path.is_file(), timeout=8.0)
        self.assertEqual(marker_path.read_text(encoding="utf-8"), "chained:producer_skill")
        time.sleep(0.15)
        self.assertEqual(len(chat.calls), 0, "0-LLM skill chaining via skill.completed must use 0 LLM calls")

        # Part C: Add a custom wake rule on consumer_skill completion -> wakes model once with event.
        life.tree.add(
            "wake_after_consumer",
            when={"event": "skill.completed", "match": {"skill": "consumer_skill"}},
            do={"wake": {"whose": "own", "mode": "wake"}},
            under="paced_own",
            before="unhandled_world",
            about="consumer_skill completed -> wake model",
        )
        marker_path.unlink()
        out3 = life.run_skill(MAIN, "producer_skill", {}, {}, {"manual": True})
        self.assertEqual(out3.get("end"), "done", out3)
        _wait(lambda: marker_path.is_file() and len(chat.calls) >= 1 and not life.busy, timeout=10.0)
        self.assertEqual(len(chat.calls), 1)

        # Part D: Self-loop depth guard stops chain at chain_depth == 8 (never infinite loops).
        life.tree.enable("wake_after_consumer", False)
        life.tree.enable("chain_producer_to_consumer", False)
        ev_at_cap = {
            "kind": "skill.completed",
            "scope": "internal",
            "data": {"skill": "producer_skill", "chain_depth": 8},
        }
        with mock.patch.object(life, "_emit_internal_event") as spy_emit:
            life.run_skill(MAIN, "producer_skill", {}, ev_at_cap, {"node": "self_loop_test"})
            spy_emit.assert_not_called()


if __name__ == "__main__":
    import unittest
    unittest.main()
