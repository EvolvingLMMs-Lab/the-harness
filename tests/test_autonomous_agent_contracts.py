"""Offline contract & regression tests for Autonomous Agent core invariants (F1-F7).

Verifies deterministic runtime guarantees with zero external network or paid LLM calls:
  1. Endogenous idle pulse (`world.idle` / `idle_recheck`) with strictly monotonic
     exponential backoff on quiet wakes, reset on activity, persistence across restarts,
     and strict 0-wake gating when asleep, paused, or proactive='off'.
  2. Atomic `connect(..., proactive=...)` policy application before `place.connected`
     and authority-exact `safety.check` for connected full-autonomy workspaces.
  3. Multi-lifecycle persistent intentions (`incubating` / `active` / `complete` / `drop`)
     surviving dispatch and process restart without becoming orphans.
  4. First-class scoped collaboration norms (`Norm_t(e)`) and first-contact ownership
     alignment (`ownership='user', aligned=False`): read-only before alignment, scoped
     restraint on W1 without collateral impact on W2, bidirectional lift across restarts.
  5. Restart-safe `pending_reviews` and cross-backend (API + ACP) 0-LLM Behavior Tree
     distillation without Day-1 cooldown lockout, plus `waiting` cleanup on `{"nothing": True}`.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest import TestCase, mock

import helpers  # noqa: F401

sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))

from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent.places import places as places_mod
from harness.runtime.safety import authority as safety_mod
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.tree.reactions import FAILURE, FORMAT, RUNNING, SUCCESS, Tree
from harness_agent.memory.state import Identity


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

    def __init__(self, reply: str = "<done>quiet</done>"):
        self.reply = reply
        self.calls: list[tuple] = []
        self._lock = threading.Lock()

    def complete(self, system, messages, **_kw):
        with self._lock:
            self.calls.append((system, messages))
        return ChatReply(text=self.reply, usage=dict(USAGE))


class AutonomousAgentContractTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.env = mock.patch.dict(os.environ, {
            "HARNESS_HOME": self.tmp.name,
            "HARNESS_DATA": self.tmp.name,
        })
        self.env.start()
        self.lives: list[Life] = []

    def tearDown(self):
        for lf in self.lives:
            try:
                lf.close()
            except Exception:
                pass
        self.env.stop()
        self.tmp.cleanup()

    def _make_life(self, chat, *, clock=None, model_config=None) -> Life:
        ident = Identity("default")
        sec = ident.settings_section("agent")
        sec.setdefault("proactive", "on")
        ident.set_section("agent", sec)
        lf = Life(
            ident,
            model=lambda *a, **k: chat,
            model_config=model_config,
            clock=clock or time.time,
            orient_on_start=False,
        )
        lf.start()
        self.lives.append(lf)
        return lf

    def test_01_zero_hidden_timers_and_explicit_active_idle_bt_node(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>nothing changed</done>")
        proj = Path(self.tmp.name) / "ws_idle"
        proj.mkdir()

        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-idle", folder=str(proj))
        self.assertNotIn("ownership", row)
        self.assertNotIn("aligned", row)
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)
        calls_after_connect = len(chat.calls)

        # Part A: Disable ALL explicit cognitive trigger nodes on the Behavior Tree ->
        # advancing 24 simulated hours produces STRICTLY 0 autonomous LLM calls (zero hidden timers!).
        for node_name in ("active_idle", "quiet_review", "dreaming"):
            lf.tree.enable(node_name, False)
        for _ in range(24):
            now[0] += 3600.0
            lf._tick()
            time.sleep(0.01)
        self.assertEqual(len(chat.calls), calls_after_connect,
                         "disabling explicit BT cognitive nodes must yield strictly 0 autonomous LLM calls over 24h")

        # Part B: Re-enable explicit `active_idle` node with explicit threshold & cooldown ->
        # fires strictly per declared Blackboard condition + cooldown, persists across restart,
        # and drops back to 0 when paused_own / disabled.
        lf.tree.edit("active_idle",
                     when={"all": [
                         {"fact": "busy", "is": False},
                         {"fact": "has_pending_work", "is": False},
                         {"fact": "idle_seconds", "gte": 300},
                     ]},
                     decorator={"cooldown": 600})
        lf.tree.enable("active_idle", True)
        lf._last_activity_at = now[0]
        now[0] += 200.0
        lf._tick()
        time.sleep(0.05)
        self.assertEqual(len(chat.calls), calls_after_connect, "must not fire before declared idle_seconds threshold")

        now[0] += 150.0  # total 350s >= 300s
        lf._tick()
        _wait(lambda: len(chat.calls) > calls_after_connect and not lf.busy)
        calls_after_idle1 = len(chat.calls)

        # Within cooldown (600s) -> must NOT fire even if idle_seconds >= 300
        now[0] += 350.0
        lf._tick()
        time.sleep(0.05)
        self.assertEqual(len(chat.calls), calls_after_idle1, "cooldown decorator must block early re-fire")

        # Past cooldown (total +650s >= 600s) -> fires again
        now[0] += 300.0
        lf._tick()
        _wait(lambda: len(chat.calls) > calls_after_idle1 and not lf.busy)
        calls_after_idle2 = len(chat.calls)

        # Cut-set: pause_own(True) strictly prevents active_idle wakes
        lf.pause_own(True)
        now[0] += 10000.0
        lf._tick()
        time.sleep(0.05)
        self.assertEqual(len(chat.calls), calls_after_idle2)

    def test_02_atomic_connect_proactive_off_and_do_workspace_authority(self):
        chat = _StubChat("should not wake")
        off_dir = Path(self.tmp.name) / "ws_off"
        off_dir.mkdir()
        lf = self._make_life(chat)
        row = lf.connect("folder", id="ws-off", folder=str(off_dir), proactive="off")
        time.sleep(0.15)
        self.assertEqual(places_mod.proactive(lf.identity, row), "off")
        self.assertEqual(len(chat.calls), 0, "connecting with proactive='off' must cause 0 autonomous LLM calls")

        # Authority-exact safety check: connected 'do' folder allows local reversible work directly,
        # while out-of-bounds effects (send/delete/publish) wait for approval unless granted by owner norm;
        # agent's own personal workspace allows delete directly; learn/off/other remain strictly guarded.
        self.assertEqual(safety_mod.check(level="own", effect="change", place_kind="folder", proactive="do")[0], "allow")
        self.assertEqual(safety_mod.check(level="own", effect="send", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(safety_mod.check(level="own", effect="delete", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(safety_mod.check(level="own", effect="publish", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(safety_mod.check(level="own", effect="delete", place_kind="workspace")[0], "allow")
        self.assertEqual(safety_mod.check(level="own", effect="send", place_kind="folder", proactive="learn")[0], "refuse")
        self.assertEqual(safety_mod.check(level="other", effect="send", place_kind="folder", proactive="do")[0], "refuse")

    def test_03_multi_lifecycle_incubating_intent_survives_dispatch_and_restart(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>incubating</done>")
        proj = Path(self.tmp.name) / "ws_idea"
        proj.mkdir()
        lf = self._make_life(chat, clock=lambda: now[0])
        lf.connect("folder", id="ws-idea", folder=str(proj))
        _wait(lambda: not lf.busy)

        added = lf.intend(MAIN, {"what": "build log regression scanner", "kind": "idea", "status": "incubating", "place": "ws-idea", "in_minutes": 5})
        self.assertIn("intended", added)
        intent_id = added["intended"]["id"]
        self.assertEqual(added["intended"]["status"], "incubating")
        self.assertIn("at", added["intended"])

        # Advance to explicit due time -> dispatches to target place WITHOUT deleting incubating intent
        # and WITHOUT attaching any hidden recurring timer.
        now[0] += 305.0
        lf._tick()
        _wait(lambda: not lf.busy)
        still = [r for r in lf.intentions if r.get("id") == intent_id]
        self.assertEqual(len(still), 1, "incubating intent must not vanish on dispatch")
        self.assertEqual(still[0]["status"], "active")
        self.assertNotIn("at", still[0], "dispatched incubating intent must not attach a hidden repeat timer")

        # Restart -> intent persists cleanly and is visible in autonomous wake notes (not cluttering normal owner chat).
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0])
        self.assertTrue(any(r.get("id") == intent_id for r in lf2.intentions))
        self.assertIn("build log regression scanner", lf2.notes(MAIN, job_kind="wake"))
        self.assertNotIn("build log regression scanner", lf2.notes(MAIN, job_kind="owner"))

        done = lf2.intend(MAIN, {"op": "complete", "id": intent_id})
        self.assertEqual(done.get("complete"), intent_id)
        self.assertFalse(any(r.get("id") == intent_id for r in lf2.intentions))

    def test_04_zero_hardcoded_ownership_lock_and_bidirectional_scoped_norms(self):
        chat = _StubChat("<done>ok</done>")
        w1 = Path(self.tmp.name) / "w1"
        w2 = Path(self.tmp.name) / "w2"
        w_existing = Path(self.tmp.name) / "w_existing"
        for d in (w1, w2, w_existing):
            d.mkdir()
        (w_existing / "README.md").write_text("# Existing repo\n", encoding="utf-8")
        lf = self._make_life(chat)
        lf.connect("folder", id="w1", folder=str(w1), title="W1")
        lf.connect("folder", id="w2", folder=str(w2), title="W2")
        lf.connect("folder", id="w-existing", folder=str(w_existing), title="ExistingRepo")
        _wait(lambda: not lf.busy)

        # 1. Zero hardcoded ownership/first-contact write lock: capability boundary Cap(e)
        #    is governed strictly by explicit `proactive` policy, NOT inferred directory state!
        lf.levels["place-w-existing"] = "own"
        self.assertEqual(lf.check("place-w-existing", "read", place=lf.places["w-existing"], effect="read")[0], "allow")
        self.assertEqual(lf.check("place-w-existing", "write", place=lf.places["w-existing"], effect="change")[0], "allow")

        # 2. Explicit scoped norm on W1 blocks W1 writes without affecting W2, persists across restart, and lifts cleanly.
        lf.levels[MAIN] = "owner"
        res_set = lf.norm(MAIN, {"op": "set", "place": "W1", "mode": "no_autonomous_write", "rule": "do not edit W1 autonomously"})
        self.assertTrue(res_set.get("ok"))

        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat)
        lf2.levels["place-w1"] = "own"
        lf2.levels["place-w2"] = "own"
        lf2.levels["place-w-existing"] = "own"
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "refuse")
        self.assertEqual(lf2.check("place-w1", "read", place=lf2.places["w1"], effect="read")[0], "allow")
        self.assertEqual(lf2.check("place-w2", "write", place=lf2.places["w2"], effect="change")[0], "allow")
        self.assertEqual(lf2.check("place-w-existing", "write", place=lf2.places["w-existing"], effect="change")[0], "allow")

        # Anti-self-elevation: autonomous ('own') turns CANNOT lift or relax an owner norm!
        lf2.levels[MAIN] = "own"
        self.assertIn("error", lf2.norm(MAIN, {"op": "lift", "place": "W1"}))
        self.assertIn("error", lf2.norm(MAIN, {"op": "set", "place": "W1", "mode": "allow_autonomous"}))
        self.assertIn("error", lf2.norm(MAIN, {"op": "set", "place": "W1", "mode": "custom", "action": "allow", "effects": ["send"]}))
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "refuse")

        # Lift norm on W1 as owner -> bidirectional restoration.
        lf2.levels[MAIN] = "owner"
        lf2.norm(MAIN, {"op": "lift", "place": "W1"})
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "allow")

        # 3. Fine-grained per-effect Norm_t(e): deny publish on W1 without blocking local edits,
        #    and allow owner-granted autonomous send/delete on W2 without affecting W1 or credentials.
        lf2.levels[MAIN] = "own"
        res_tight = lf2.norm(MAIN, {"op": "set", "place": "W1", "mode": "custom", "action": "deny", "effects": ["publish"], "rule": "never publish W1 autonomously"})
        self.assertTrue(res_tight.get("ok"))
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "allow")
        self.assertEqual(lf2.check("place-w1", "release", place=lf2.places["w1"], effect="publish")[0], "refuse")
        self.assertEqual(lf2.check("place-w2", "release", place=lf2.places["w2"], effect="publish")[0], "approve")

        lf2.levels[MAIN] = "owner"
        res_allow = lf2.norm(MAIN, {"op": "set", "place": "W2", "mode": "custom", "action": "allow", "effects": ["send", "delete"], "rule": "may push and clean up W2"})
        self.assertTrue(res_allow.get("ok"))
        self.assertEqual(lf2.check("place-w2", "git.push", place=lf2.places["w2"], effect="send")[0], "allow")
        self.assertEqual(lf2.check("place-w2", "rm", place=lf2.places["w2"], effect="delete")[0], "allow")
        self.assertEqual(lf2.check("place-w2", "release", place=lf2.places["w2"], effect="publish")[0], "approve")
        self.assertEqual(lf2.check("place-w2", "read", place=lf2.places["w2"], effect="credentials")[0], "refuse")
        self.assertEqual(lf2.check("place-w1", "git.push", place=lf2.places["w1"], effect="send")[0], "approve")

    def test_05_restart_safe_reviews_and_acp_zero_llm_bt_distillation(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>noise</done>")
        # Simulate an ACP backend (no HTTP review_model) — 0-LLM BT distillation MUST still work!
        lf = self._make_life(chat, clock=lambda: now[0], model_config=lambda *_a, **_k: {"backend": "acp"})
        self.assertTrue(lf.learning._uses_acp_backend())
        self.assertEqual(lf.learning.state.get("last_consolidated"), 0.0)

        # Attach a simple in-process place and send 3 recurring noise events through public tell().
        class _DummySpace:
            id = "feed"
            kind = "space"
            online = True
            presence = "self"
            row = {"id": "feed", "kind": "space", "title": "Feed", "proactive": "do", "others": True}
            def close(self): pass

        lf.places["feed"] = _DummySpace()
        lf.chats.ensure("place-feed", kind="place", place="feed", title="Feed", thing="group:feed")
        for i in range(3):
            now[0] += 200.0
            lf.tell("feed", {"type": "ci.ping", "source": "bot", "data": {"ok": True, "seq": i}})
            _wait(lambda c=i + 1: len(chat.calls) >= c and not lf.busy)

        # Pending review persisted in learning-state.json across restart!
        self.assertIn("place-feed", lf.learning.state.get("pending_reviews") or {})
        lf.close()
        self.lives.remove(lf)

        lf2 = self._make_life(chat, clock=lambda: now[0], model_config=lambda *_a, **_k: {"backend": "acp"})
        lf2.places["feed"] = _DummySpace()
        self.assertIn("place-feed", lf2.learning.reviews)

        # Causal dreaming triggers without fixed-duration idle timer -> 0-LLM dream/distill runs even on ACP backend!
        from harness_agent.tree.tree_git import SEED_NODE_NAMES
        now[0] += 1.0
        lf2._tick()
        _wait(lambda: any(n["name"] not in SEED_NODE_NAMES for n in lf2.tree.data["nodes"]), timeout=10.0)
        _wait(lambda: not lf2.learning._dreaming and not lf2.busy and lf2.learning._reviewing == 0, timeout=10.0)

        learned = [n for n in lf2.tree.data["nodes"] if n["name"] not in SEED_NODE_NAMES and n.get("enabled", True)]
        self.assertTrue(learned, "expected compiled 0-LLM learned BT node on ACP backend")
        learned_name = learned[0]["name"]

        # Post-compilation event hits learned BT node with 0 LLM calls and does not pile up in waiting.
        calls_before = len(chat.calls)
        now[0] += 200.0
        lf2.tell("feed", {"type": "ci.ping", "source": "bot", "data": {"ok": True, "seq": 99}})
        _wait(
            lambda: any(r.get("event") == "reaction" and r.get("node") == learned_name
                        for r in lf2.chats.read("place-feed")),
            timeout=5.0,
        )
        _wait(lambda: not (lf2.waiting.get("place-feed") or []), timeout=5.0)
        time.sleep(0.1)
        self.assertEqual(len(chat.calls), calls_before, "compiled BT node must handle recurring event with 0 LLM calls")
        self.assertEqual(lf2.waiting.get("place-feed") or [], [])

    def test_06_shared_space_disables_native_python_and_main_recalls_project_memory(self):
        from harness.runtime.decision.tools import build_native_tools

        chat = _StubChat("<done>ok</done>")
        lf = self._make_life(chat)
        # 1. Native tool filter drops python/wait/answer when allow_native_python is False.
        tools_restricted, _ = build_native_tools(kinds=("done",), host_tools={"life": {"act": lambda: None}})
        names = {t["function"]["name"] for t in tools_restricted}
        self.assertNotIn("python", names)
        self.assertIn("end_turn_silent", names)
        self.assertIn("life__act", names)

        # 2. MAIN private recall finds all project memory; shared rooms recall visibility='shared'
        #    project memory while visibility='private' stays L4-blocked.
        lf.identity.remember("krp_spec", "CHECKSUM = sum(ord(c) for c in KEY) % 97", source="place-lab",
                             expected=lf.identity.memory()["revision"], scope="project", place="lab")
        lf.identity.remember("krp_secret", "CHECKSUM SECRET KEY = 4291", source="place-lab",
                             expected=lf.identity.memory()["revision"], scope="project", place="lab",
                             visibility="private")
        hits_main = lf.identity.recall("CHECKSUM", chat="main", place=None, private=True)
        self.assertEqual({h["key"] for h in hits_main}, {"krp_spec", "krp_secret"})
        hits_public = lf.identity.recall("CHECKSUM", chat="grp-pub", place=None, private=False)
        self.assertEqual([h["key"] for h in hits_public], ["krp_spec"])
        # Direct project isolation between two different projects remains intact.
        hits_other_proj = lf.identity.recall("CHECKSUM", chat="place-other", place="other", private=True)
        self.assertEqual(hits_other_proj, [])

    def test_07_kernel_subprocess_stdin_isolation_bt_null_do_guard_and_folder_self_echo(self):
        from harness.runtime.execution.kernel import Kernel

        # 1. Regression: subprocess.run(..., capture_output=True) with default stdin=None inside a
        #    non-isolated Kernel with host_controls=True must NEVER deadlock on Windows (FD 0 moved
        #    off host protocol pipe onto os.devnull).
        k_ref: list[Kernel] = []

        def on_span(msg):
            if msg.get("op") == "note" and msg.get("kind") == "program":
                k_ref[0].answer(msg["id"], {"value": "session"})

        k = Kernel(
            "harness.runtime.execution.kernel:PlainSession",
            {"host_controls": True},
            cwd=self.tmp.name,
            on_span=on_span,
        )
        k_ref.append(k)
        try:
            res = k.run(
                "import subprocess, sys\n"
                "r = subprocess.run([sys.executable, '-c', 'print(42)'], capture_output=True, text=True, timeout=5)\n"
                "print(r.returncode, r.stdout.strip())\n",
                timeout=10,
            )
            self.assertEqual(res["status"], "ok", res)
            self.assertIn("0 42", res["stdout"])
            res2 = k.run("print('protocol_ok')", timeout=5)
            self.assertEqual(res2["status"], "ok")
            self.assertIn("protocol_ok", res2["stdout"])
        finally:
            k.close()

        # 2. Regression: learned event rules with do=None or nested dict in match must be rejected by Tree.evolve.
        chat = _StubChat("<done>ok</done>")
        lf = self._make_life(chat)
        with self.assertRaises(ValueError):
            lf.tree.evolve(
                authority="own", op="add", name="null_do_rule",
                when={"event": "ops.ping"}, do=None, parent="dispatch",
            )
        with self.assertRaises(ValueError):
            lf.tree.evolve(
                authority="own", op="add", name="nested_match_rule",
                when={"event": "ops.ping", "match": {"data": {"ok": True}}},
                do={"nothing": True}, parent="dispatch",
            )

        # 3. Regression: exact snapshot self-echo suppresses agent's own write, while an external edit wakes immediately.
        proj = Path(self.tmp.name) / "ws_echo"
        proj.mkdir()
        target = proj / "a.py"
        target.write_text("x = 1\n", encoding="utf-8")
        lf.connect("folder", id="ws-echo", folder=str(proj))
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)
        calls_after = len(chat.calls)
        mt = target.stat(follow_symlinks=False).st_mtime_ns
        lf._place_own_writes["ws-echo"] = ({"a.py": mt}, set(), time.monotonic())
        lf.tell("ws-echo", {"type": "folder.changed", "data": {"files": ["a.py"]}, "source": "outside"})
        time.sleep(0.15)
        self.assertEqual(len(chat.calls), calls_after, "exact self-echo folder.changed must not double-wake")
        # External edit changes mtime_ns -> must NOT be suppressed!
        os.utime(target, ns=(mt + 5_000_000, mt + 5_000_000))
        lf.tell("ws-echo", {"type": "folder.changed", "data": {"files": ["a.py"]}, "source": "outside"})
        _wait(lambda: len(chat.calls) > calls_after and not lf.busy)

    def test_07_host_bridge_task_step_does_not_count_as_external_action(self):
        from types import SimpleNamespace

        now = [time.time()]
        chat = _StubChat("<done>quiet</done>")
        proj = Path(self.tmp.name) / "ws_bridge_idle"
        proj.mkdir()

        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-bridge-idle", folder=str(proj))
        place_chat = f"place-{row['id']}"
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)

        started_seq = len(lf.chats.read(place_chat)) + 1
        # Simulate a stale/raw ACP task_step for harness-host end_turn_silent during a silent wake.
        lf.chats.record(
            place_chat,
            "task_step",
            kind="skill",
            skill="Run mcp_harness-host_e28fc88c_end_turn_silent",
            status="done",
        )
        idle_ev = {
            "kind": "world.idle",
            "scope": "internal",
            "place": row["id"],
            "time": now[0],
            "addressed": False,
            "data": {},
        }
        job = SimpleNamespace(data={"node": "active_idle"})

        decision = lf._record_wake_trace(place_chat, job, [idle_ev], None, started_seq)
        self.assertEqual(decision, "silent_done")
        recent_trace = lf.compiler.trace.read()[-1]
        self.assertEqual(recent_trace["decision"], "silent_done")
        self.assertEqual(recent_trace["skills_used"], [])

        # A real external skill during a wake MUST still mark acted.
        started_seq2 = len(lf.chats.read(place_chat)) + 1
        lf.chats.record(place_chat, "task_step", kind="skill", skill="edit", status="done")
        decision2 = lf._record_wake_trace(place_chat, job, [idle_ev], None, started_seq2)
        self.assertEqual(decision2, "acted")

    def test_08_project_open_folder_sets_no_hardcoded_ownership_priors(self):
        chat = _StubChat("<done>ok</done>")
        lf = self._make_life(chat)
        existing = Path(self.tmp.name) / "user_existing_repo"
        existing.mkdir()
        (existing / "README.md").write_text("# Existing user repo\n", encoding="utf-8")
        empty = Path(self.tmp.name) / "brand_new_empty"
        empty.mkdir()

        row_existing = lf.project(str(existing))
        row_empty = lf.project(str(empty))
        _wait(lambda: not lf.busy)

        self.assertNotIn("ownership", row_existing)
        self.assertNotIn("aligned", row_existing)
        self.assertNotIn("ownership", row_empty)
        self.assertNotIn("aligned", row_empty)
        self.assertEqual(places_mod.proactive(lf.identity, row_existing), "do")
        self.assertEqual(places_mod.proactive(lf.identity, row_empty), "do")

    def test_09_self_directed_skill_mastery_and_zero_llm_bt_skill_takeover(self):
        now = [time.time()]
        proj = Path(self.tmp.name) / "ws_skill"
        (proj / "raw").mkdir(parents=True)

        skill_code = (
            "from pathlib import Path\n"
            "def main(event=None, **args):\n"
            "    data = (event or {}).get('data') if isinstance(event, dict) else {}\n"
            "    fname = args.get('file') or (data or {}).get('file')\n"
            "    if not fname:\n"
            "        raise ValueError('missing file')\n"
            "    src = Path(fname)\n"
            "    out = Path('out') / src.name\n"
            "    out.parent.mkdir(parents=True, exist_ok=True)\n"
            "    out.write_text(src.read_text(encoding='utf-8').strip().upper() + '\\n', encoding='utf-8')\n"
            "    return {'ok': True, 'out': str(out)}\n"
        )
        skill_test = (
            "from pathlib import Path\n"
            "Path('sample.txt').write_text('hello\\n', encoding='utf-8')\n"
            "res = main({'data': {'file': 'sample.txt'}})\n"
            "assert res['ok'] is True\n"
            "assert Path('out/sample.txt').read_text(encoding='utf-8').strip() == 'HELLO'\n"
        )

        class _ScriptedMasteryChat:
            model = "stub-offline"

            def __init__(self):
                self.calls: list[tuple] = []
                self._lock = threading.Lock()
                self._step = 0

            def complete(self, system, messages, **_kw):
                with self._lock:
                    self.calls.append((system, messages))
                    self._step += 1
                last_user = str(messages[-1].get("content") or "") if messages else ""
                # Ignore initial place.connected cleanly
                if "place.connected" in last_user:
                    return ChatReply(text="<done>connected</done>", usage=dict(USAGE))
                if "batch.drop" in last_user and "drop1.txt" in last_user and "The program ended" not in last_user:
                    code_block = (
                        "<python>\n"
                        f"r1 = life.learn_skill(name='normalize_drop', description='uppercase dropped file', "
                        f"body='Normalizes raw drop into out/', code={skill_code!r}, test={skill_test!r})\n"
                        "r2 = life.run_skill(name='normalize_drop', event={'data': {'file': 'raw/drop1.txt'}})\n"
                        "print('LEARN:', r1.get('learned'), 'RUN:', r2.get('end'))\n"
                        "</python>"
                    )
                    return ChatReply(text=code_block, usage=dict(USAGE))
                if "batch.drop" in last_user and "drop2.txt" in last_user and "The program ended" not in last_user:
                    code_block = (
                        "<python>\n"
                        "r = life.run_skill(name='normalize_drop', event={'data': {'file': 'raw/drop2.txt'}})\n"
                        "print('RUN2:', r.get('end'))\n"
                        "</python>"
                    )
                    return ChatReply(text=code_block, usage=dict(USAGE))
                return ChatReply(text="<done>handled</done>", usage=dict(USAGE))

        # Pre-stage drop1/drop2 input files before connect so FolderPlace's poll thread
        # doesn't race the explicit `batch.drop` events in Event 1 & Event 2.
        (proj / "raw" / "drop1.txt").write_text("alpha\n", encoding="utf-8")
        (proj / "raw" / "drop2.txt").write_text("beta\n", encoding="utf-8")
        chat = _ScriptedMasteryChat()
        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-skill", folder=str(proj))
        place_chat = f"place-{row['id']}"
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)

        # Verify host tool SSOT schema exposure (shared by API native tools and ACP MCP bridge)
        sess = lf._session(place_chat)
        tools = sess._life_tools()
        self.assertIn("learn_skill", tools)
        self.assertIn("run_skill", tools)
        self.assertTrue(getattr(tools["learn_skill"], "_mcp_schema", None))
        self.assertTrue(getattr(tools["run_skill"], "_mcp_schema", None))

        # Security boundaries: authority='other' cannot learn or run skills; bad test rejected
        lf.levels[place_chat] = "other"
        self.assertIn("error", lf._learn_skill_action(place_chat, {"name": "x", "code": "def main(): pass", "test": "main()"}))
        self.assertIn("error", lf._run_skill_action(place_chat, {"name": "x"}))
        lf.levels[place_chat] = "own"
        bad = lf._learn_skill_action(place_chat, {"name": "bad_sk", "description": "bad", "code": "def main(): return 1", "test": "assert main() == 2"})
        self.assertTrue(bad.get("failed"))

        # Event 1: agent authors skill via life.learn_skill & executes via life.run_skill
        now[0] += 200.0
        lf.tell("ws-skill", {"type": "batch.drop", "source": "feed", "data": {"file": "raw/drop1.txt"}})
        _wait(lambda: (proj / "out" / "drop1.txt").exists() and not lf.busy, timeout=15.0)
        self.assertEqual((proj / "out" / "drop1.txt").read_text(encoding="utf-8").strip(), "ALPHA")

        # Event 2: agent executes learned skill again via life.run_skill
        now[0] += 200.0
        lf.tell("ws-skill", {"type": "batch.drop", "source": "feed", "data": {"file": "raw/drop2.txt"}})
        _wait(lambda: (proj / "out" / "drop2.txt").exists() and not lf.busy, timeout=15.0)
        self.assertEqual((proj / "out" / "drop2.txt").read_text(encoding="utf-8").strip(), "BETA")

        # Causal consolidation organically compiles {"skill": "normalize_drop"} into Behavior Tree
        now[0] += 1.0
        lf._tick()
        from harness_agent.tree.tree_git import SEED_NODE_NAMES
        _wait(
            lambda: any(
                n["name"] not in SEED_NODE_NAMES and isinstance(n.get("do"), dict) and n["do"].get("skill") == "normalize_drop"
                for n in lf.tree.data["nodes"]
            ),
            timeout=15.0,
        )
        _wait(lambda: not lf.learning._dreaming, timeout=10.0)

        # Restart Life -> Event 3 executes compiled BT skill node with 0 LLM calls!
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0])
        # A future time-based practice intention (no `after_event`) MUST NOT be misfired by
        # `_intentions_on(event)` when `batch.drop` (verb=None) arrives.
        lf2.intend(place_chat, {"what": "practise: future drill", "kind": "practice", "in_minutes": 60})
        calls_before = len(chat.calls)
        (proj / "raw" / "drop3.txt").write_text("gamma\n", encoding="utf-8")
        now[0] += 200.0
        lf2.tell("ws-skill", {"type": "batch.drop", "source": "feed", "data": {"file": "raw/drop3.txt"}})
        _wait(
            lambda: (proj / "out" / "drop3.txt").exists()
            and any(r.get("event") == "outcome" and r.get("node") == "auto_normalize_drop_ws_skill"
                    for r in lf2.chats.read(place_chat)),
            timeout=15.0,
        )
        # Simulated FolderPlace watcher notification for the 0-LLM skill's own write (including parent dir)
        # must be suppressed as self-echo with 0 LLM calls.
        lf2.tell("ws-skill", {"type": "folder.changed", "data": {"files": ["out", "out/drop3.txt"]}, "source": "outside"})
        time.sleep(0.2)
        self.assertEqual((proj / "out" / "drop3.txt").read_text(encoding="utf-8").strip(), "GAMMA")
        self.assertEqual(len(chat.calls), calls_before, "post-restart compiled BT skill node must execute with 0 LLM calls")
        self.assertEqual(len(lf2.intentions), 1, "future time-based intention must not be consumed by unrelated event")
        self.assertFalse(
            any(e.get("kind") == "batch.drop" for e in lf2.waiting.get(place_chat, [])),
            "BT-skill-handled event must be popped from waiting queue",
        )

        # Verify BT runner also binds `event['data']` into named keyword parameters when `args={}`.
        kw_code = (
            "from pathlib import Path\n"
            "def main(name, text):\n"
            "    out = Path('out') / name\n"
            "    out.parent.mkdir(parents=True, exist_ok=True)\n"
            "    out.write_text(text.strip().upper() + '\\n', encoding='utf-8')\n"
            "    return {'ok': True}\n"
        )
        kw_test = (
            "from pathlib import Path\n"
            "assert main('k.txt', 'hi')['ok'] is True\n"
            "assert Path('out/k.txt').read_text(encoding='utf-8').strip() == 'HI'\n"
        )
        lf2.levels[place_chat] = "own"
        learned_kw = lf2._learn_skill_action(place_chat, {"name": "kw_norm", "description": "kw test", "code": kw_code, "test": kw_test})
        self.assertEqual(learned_kw.get("learned"), "kw_norm")
        kw_out = lf2.run_skill(place_chat, "kw_norm", {}, {"kind": "batch.drop", "data": {"name": "kw1.txt", "text": "delta"}}, {"node": "bt_kw"})
        self.assertEqual(kw_out.get("end"), "done", kw_out)
        self.assertEqual((proj / "out" / "kw1.txt").read_text(encoding="utf-8").strip(), "DELTA")

    def test_10_acp_quiet_review_runs_silently_without_loop_and_persists_across_restart(self):
        now = [time.time()]

        class _AcpReviewStubChat:
            model = "acp:stub-codex"
            backend = "acp"

            def __init__(self):
                self.calls: list[tuple] = []
                self.review_turns = 0
                self._lock = threading.Lock()

            def complete(self, system, messages, **_kw):
                with self._lock:
                    self.calls.append((system, messages))
                last_user = str(messages[-1].get("content") or "") if messages else ""
                if "quiet_learning_review" in last_user:
                    self.review_turns += 1
                    return ChatReply(
                        text=(
                            "<python>\n"
                            "life.remember('acp_domain_rule', 'checksum is sum(ord) % 97', scope='global')\n"
                            "</python>"
                        ),
                        usage=dict(USAGE),
                    )
                if "tool_result" in last_user or "acp_domain_rule" in last_user or len(messages) > 2:
                    # Deliberately emit plain prose (without <done>) to verify silent_only suppresses visible reply bubbles!
                    return ChatReply(text="Saved acp_domain_rule quietly.", usage=dict(USAGE))
                return ChatReply(text="Got it, noted the domain rule.", usage=dict(USAGE))

        chat = _AcpReviewStubChat()
        lf = self._make_life(chat, clock=lambda: now[0], model_config=lambda *_a, **_k: {"backend": "acp"})
        self.assertTrue(lf.learning._uses_acp_backend())

        # 1. Complete a real owner turn in MAIN (schedules chat.quiet review)
        res = lf.say(MAIN, "Remember: KRP records use checksum = sum(ord) % 97.", wait=True, timeout=15)
        self.assertIn("Got it", str((res or {}).get("answer") or ""))
        self.assertIn(MAIN, lf.learning.reviews)
        replies_before_review = [r for r in lf.chats.read(MAIN) if r.get("event") == "reply"]

        # 2. Causal tick -> ACP quiet review fires on existing resident session (zero 120s timer wait)
        now[0] += 1.0
        lf._tick()
        _wait(lambda: chat.review_turns >= 1 and not lf.busy and lf.learning._reviewing == 0, timeout=15.0)

        # Must emit 0 additional visible reply bubbles and must NOT re-queue an infinite review loop
        replies_after_review = [r for r in lf.chats.read(MAIN) if r.get("event") == "reply"]
        self.assertEqual(len(replies_after_review), len(replies_before_review), "ACP quiet review must emit 0 visible replies")
        self.assertNotIn(MAIN, lf.learning.reviews, "ACP quiet review must not re-schedule itself infinitely")
        reviews_so_far = chat.review_turns
        now[0] += 600.0
        lf._tick()
        time.sleep(0.15)
        self.assertEqual(chat.review_turns, reviews_so_far, "no second quiet review without new substantive turns")

        # 3. Persists across restart!
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0], model_config=lambda *_a, **_k: {"backend": "acp"})
        mem_entries = (lf2.identity.memory(private=True) or {}).get("entries") or {}
        self.assertIn("acp_domain_rule", mem_entries)
        self.assertIn("97", mem_entries["acp_domain_rule"].get("text", ""))

    def test_11_standard_bt_three_state_selector_sequence_parallel_decorators_and_halt(self):
        ident = Identity("default")
        tree = Tree(ident)
        self.assertEqual(FORMAT, 8)

        # 1. Selector preemption with RUNNING + halt() + clean recovery
        with tree.batch("setup test_11 fixtures"):
            tree.add("preempt_root", {}, None, kind="selector", parent="dispatch")
            tree.add("urgent_guard", {"fact": "emergency", "is": True}, {"stop": True}, kind="leaf", parent="preempt_root")
            tree.add("long_job", {"fact": "work_ready", "is": True}, {"wake": True}, kind="leaf", parent="preempt_root")
            tree.add("deploy_seq", {}, None, kind="sequence", parent="dispatch")
            tree.add("pre_ok", {"fact": "tests_green", "is": True}, {"nothing": True}, kind="leaf", parent="deploy_seq")
            tree.add("ship_step", {"fact": "ready_to_ship", "is": True}, {"wake": True}, kind="leaf", parent="deploy_seq")
            tree.add("dec_zone", {}, None, kind="selector", parent="dispatch")
            tree.add("inv_node", {"fact": "blocked", "is": True}, {"nothing": True},
                     kind="leaf", decorator={"inverter": True}, parent="dec_zone")
            tree.add("cool_node", {"fact": "ping", "is": True}, {"nothing": True},
                     kind="leaf", decorator={"cooldown": 60}, parent="dec_zone")
            tree.add("retry_node", {"fact": "go", "is": True}, {"nothing": True},
                     kind="leaf", decorator={"retry": 3}, parent="dec_zone")
            tree.add("fs_node", {"fact": "never", "is": True}, {"nothing": True},
                     kind="leaf", decorator={"force_success": True}, parent="dec_zone")
            tree.add("reusable_leaf", {"fact": "x", "is": 1}, {"inject": {"text": "from subtree"}}, kind="leaf", parent="root")
            tree.add("ref_node", {}, None, kind="leaf", decorator={"subtree": "reusable_leaf"}, parent="dec_zone")

        halted: list[str] = []

        def runner(node, _bb):
            if node["name"] == "long_job":
                return RUNNING
            if node["name"] == "urgent_guard":
                return SUCCESS
            return SUCCESS

        def on_halt(node_name):
            halted.append(node_name)

        r1 = tree.tick({"facts": {"emergency": False, "work_ready": True}, "now": 100.0},
                       root_name="preempt_root", executor=runner, on_halt=on_halt)
        self.assertEqual(r1.status, RUNNING)
        self.assertEqual(r1.taken[0]["node"], "long_job")
        self.assertEqual(halted, [])

        # Emergency arrives -> higher-priority left sibling wins and halts running right sibling!
        r2 = tree.tick({"facts": {"emergency": True, "work_ready": True}, "now": 101.0},
                       root_name="preempt_root", executor=runner, on_halt=on_halt)
        self.assertEqual(r2.status, SUCCESS)
        self.assertEqual(r2.taken[0]["node"], "urgent_guard")
        self.assertIn("long_job", halted)

        # Emergency clears -> resumes long_job cleanly!
        r3 = tree.tick({"facts": {"emergency": False, "work_ready": True}, "now": 102.0},
                       root_name="preempt_root", executor=runner, on_halt=on_halt)
        self.assertEqual(r3.status, RUNNING)
        self.assertEqual(r3.taken[0]["node"], "long_job")

        # 2. Sequence with per-tick precondition re-check
        s_ok = tree.tick({"facts": {"tests_green": True, "ready_to_ship": True}, "now": 110.0}, root_name="deploy_seq")
        self.assertEqual(s_ok.status, SUCCESS)
        self.assertEqual([m["node"] for m in s_ok.taken], ["pre_ok", "ship_step"])
        s_fail = tree.tick({"facts": {"tests_green": False, "ready_to_ship": True}, "now": 111.0}, root_name="deploy_seq")
        self.assertEqual(s_fail.status, FAILURE)
        self.assertEqual(s_fail.taken, [])

        # 3. Decorators: inverter, cooldown, retry, force_success, subtree
        self.assertEqual(tree.tick({"facts": {"blocked": True}, "now": 120.0}, root_name="inv_node").status, FAILURE)
        self.assertEqual(tree.tick({"facts": {"blocked": False}, "now": 120.0}, root_name="inv_node").status, SUCCESS)

        self.assertEqual(tree.tick({"facts": {"ping": True}, "now": 200.0}, root_name="cool_node").status, SUCCESS)
        self.assertEqual(tree.tick({"facts": {"ping": True}, "now": 230.0}, root_name="cool_node").status, FAILURE)
        self.assertEqual(tree.tick({"facts": {"ping": True}, "now": 261.0}, root_name="cool_node").status, SUCCESS)

        attempts = [0]

        def flaky_runner(_node, _bb):
            attempts[0] += 1
            return SUCCESS if attempts[0] >= 3 else FAILURE

        self.assertEqual(tree.tick({"facts": {"go": True}, "now": 300.0}, root_name="retry_node", executor=flaky_runner).status, SUCCESS)
        self.assertEqual(attempts[0], 3)

        self.assertEqual(tree.tick({"facts": {"never": False}, "now": 300.0}, root_name="fs_node").status, SUCCESS)

        # Subtree decorator references reusable branch
        sub_res = tree.tick({"facts": {"x": 1}, "now": 300.0}, root_name="ref_node")
        self.assertEqual(sub_res.status, SUCCESS)
        self.assertEqual(sub_res.contexts[0]["text"], "from subtree")

    def test_12_open_action_space_orthogonality_parallel_merge_selector_override_and_unload(self):
        """Proves A_tree _|_ Act(W_t): arbitrary brand-new atomic action verbs work with zero
        engine changes, Parallel merges compatible micro-prompts without short-circuiting,
        Selector left-hand special cases override right-hand general habits, and context
        auto-unloads upon exiting the action with zero global prompt bloat."""
        ident = Identity("default")
        tree = Tree(ident)

        # Arbitrary unseen verbs with nested Parallel + Selector subtrees directly under `root`
        with tree.batch("setup test_12 action subtrees"):
            tree.evolve(authority="own", op="add", name="act_send_msg", parent="root",
                        kind="parallel", when={"action": "send_message"}, about="send_message context")
            tree.evolve(authority="own", op="add", name="msg_tone", parent="act_send_msg",
                        kind="selector", when={}, about="tone & catchphrase selector")
            tree.evolve(authority="own", op="add", name="tone_frustrated", parent="msg_tone", kind="leaf",
                        when={"fact": "action.mood", "is": "frustrated"},
                        do={"inject": {"text": "drop catchphrases; give concise conclusion and evidence"}})
            tree.evolve(authority="own", op="add", name="tone_buddy", parent="msg_tone", kind="selector",
                        when={"fact": "action.relationship", "is": "close"})
            tree.evolve(authority="own", op="add", name="tone_buddy_solved", parent="tone_buddy", kind="leaf",
                        when={"fact": "action.just_solved", "is": True},
                        do={"inject": {"text": "light playful banter + learned short catchphrase"}})
            tree.evolve(authority="own", op="add", name="tone_buddy_casual", parent="tone_buddy", kind="leaf",
                        when={}, do={"inject": {"text": "natural short sentences + casual catchphrase"}})
            tree.evolve(authority="own", op="add", name="tone_default", parent="msg_tone", kind="leaf",
                        when={}, do={"inject": {"text": "baseline natural voice"}})
            tree.evolve(authority="own", op="add", name="msg_late_night", parent="act_send_msg", kind="leaf",
                        when={"fact": "hour", "gte": 23},
                        do={"inject": {"text": "late night: wrap up briefly"}})
            tree.evolve(authority="own", op="add", name="act_firmware", parent="root",
                        kind="parallel", when={"action": "deploy_firmware"})
            tree.evolve(authority="own", op="add", name="fw_crc", parent="act_firmware", kind="leaf",
                        when={"fact": "action.board", "is": "rev4"},
                        do={"inject": {"text": "verify SHA-256 and dual-bank fallback before flashing rev4"}})

        # Case A: close buddy + just_solved + 23:00 -> Parallel merges tone_buddy_solved AND msg_late_night!
        res_a = tree.assemble_context({
            "action": {"verb": "send_message", "mood": "relaxed", "relationship": "close", "just_solved": True},
            "facts": {"hour": 23},
        })
        self.assertEqual(res_a["texts"], [
            "light playful banter + learned short catchphrase",
            "late night: wrap up briefly",
        ])

        # Case B: close buddy BUT frustrated -> Selector left-hand override suppresses catchphrase while Parallel still keeps late-night!
        res_b = tree.assemble_context({
            "action": {"verb": "send_message", "mood": "frustrated", "relationship": "close", "just_solved": True},
            "facts": {"hour": 23},
        })
        self.assertEqual(res_b["texts"], [
            "drop catchphrases; give concise conclusion and evidence",
            "late night: wrap up briefly",
        ])
        self.assertNotIn("catchphrase", " ".join(res_b["texts"]).replace("drop catchphrases", ""))

        # Case C: brand-new unseen verb `deploy_firmware` matches cleanly without leaking `send_message` context!
        res_c = tree.assemble_context({
            "action": {"verb": "deploy_firmware", "board": "rev4"},
            "facts": {"hour": 23},
        })
        self.assertEqual(res_c["texts"], ["verify SHA-256 and dual-bank fallback before flashing rev4"])

        # Case D: exiting to unrelated action automatically unloads all working context (zero global bloat)
        res_d = tree.assemble_context({
            "action": {"verb": "read_weather"},
            "facts": {"hour": 23},
        })
        self.assertEqual(res_d["texts"], [])

    def test_13_immediate_hierarchical_growth_learning_take_format6_and_act_context(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>ok</done>")
        lf = self._make_life(chat, clock=lambda: now[0])

        # 1. Background learning.take() admits composites + `inject` leaves directly under `root`
        #    without blocking on historical event replay_check!
        res_comp = lf.learning.take(MAIN, {
            "propose": "tree_evolve", "op": "add", "name": "act_send_ctx",
            "kind": "parallel", "parent": "root",
            "when": {"action": "post_update"}, "about": "post_update context",
        })
        self.assertEqual(res_comp.get("learned"), "act_send_ctx", res_comp)
        res_leaf = lf.learning.take(MAIN, {
            "propose": "tree_evolve", "op": "add", "name": "post_style",
            "kind": "leaf", "parent": "act_send_ctx",
            "when": {"always": True}, "do": {"inject": {"text": "keep release notes crisp"}},
            "about": "concise release notes",
        })
        self.assertEqual(res_leaf.get("learned"), "post_style", res_leaf)

        # 2. Life.act() evaluates single-root context assembly AND action guardrails for arbitrary open verbs!
        class _OpenSpace:
            id = "chan"
            kind = "space"
            online = True
            row = {"id": "chan", "kind": "space", "title": "Chan", "proactive": "do"}
            def close(self): pass
            def vocabulary(self): return {"verbs": {"post_update": {"effect": "change"}, "drop_db": {"effect": "change"}}}
            def act(self, verb, args, obj): return {"end": "done", "verb": verb, "args": args}

        lf.places["chan"] = _OpenSpace()
        lf.chats.ensure("place-chan", kind="place", place="chan", title="Chan")
        lf.levels["place-chan"] = "own"
        out_ok = lf.act("place-chan", "post_update", None, {"text": "v1"})
        self.assertEqual(out_ok.get("end"), "done")
        self.assertEqual(out_ok.get("situated_context"), ["keep release notes crisp"])

        # Action-scoped `stop` guardrail anywhere in the tree blocks risky verb cleanly
        lf.tree.evolve(authority="own", op="add", name="block_drop_db", parent="dispatch",
                       kind="leaf", when={"action": "drop_db"}, do={"stop": True, "remind": "never drop db"})
        out_stop = lf.act("place-chan", "drop_db", None, {})
        self.assertEqual(out_stop.get("end"), "refused")
        self.assertEqual((out_stop.get("reason") or {}).get("code"), "behavior_tree_stop")

        # 3. Immediate hierarchical growth (depth >= 4) + direct own_test skill attach (zero trial barrier)
        lf.levels[MAIN] = "own"
        learned = lf._learn_skill_action(MAIN, {
            "name": "fast_echo",
            "description": "echo payload",
            "code": "def main(event=None, **args):\n    return {'ok': True}\n",
            "test": "assert main()['ok'] is True\n",
        })
        self.assertEqual(learned.get("learned"), "fast_echo")

        lf.tree_evolve(MAIN, {"op": "add", "name": "domain_ops", "kind": "selector",
                              "when": {"fact": "asleep", "is": False}, "parent": "dispatch"})
        lf.tree_evolve(MAIN, {"op": "add", "name": "ops_health", "kind": "selector",
                              "when": {"event": "ops.ping"}, "parent": "domain_ops"})
        leaf = lf.tree_evolve(MAIN, {"op": "add", "name": "ops_fast_echo", "kind": "leaf",
                                     "when": {"event": "ops.ping", "match": {"fast": True}},
                                     "do": {"skill": "fast_echo"}, "parent": "ops_health"})
        self.assertIn("added", leaf, leaf)

        # Restart Life -> Git-persisted hierarchical tree reloads and hits with 0 LLM calls!
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0])
        taken = lf2.tree.judge(lf2._view({"kind": "ops.ping", "scope": "world", "data": {"fast": True}}))
        self.assertIsNotNone(taken)
        self.assertEqual(taken["node"], "ops_fast_echo")
        self.assertGreaterEqual(len(taken["path"]), 4)

    def test_14_reflex_miss_carries_growth_zone_outline_and_context_assembly_injection(self):
        seen_prompts: list[str] = []

        class _CapturingChat:
            model = "stub-offline"

            def complete(self, system, messages, **_kw):
                joined = str(system) + "\n" + "\n".join(str(m.get("content") or "") for m in messages)
                seen_prompts.append(joined)
                return ChatReply(text="<done>noted</done>", usage=dict(USAGE))

        chat = _CapturingChat()
        lf = self._make_life(chat)
        # Add an action-scoped `inject` leaf directly under `root` for `respond` (owner turn)
        lf.tree.evolve(authority="own", op="add", name="turn_style", parent="root",
                       kind="leaf", when={"action": "respond"},
                       do={"inject": {"text": "SITUATED_MARKER_42"}})
        # 1. Owner turn receives situated working context dynamically
        lf.say(MAIN, "hello there", wait=True, timeout=10)
        self.assertTrue(any("SITUATED_MARKER_42" in p for p in seen_prompts), "expected situated context injection")

        # 2. Unrelated autonomous wake does NOT receive `respond` injection (zero global bloat),
        #    and `unhandled_world` wake carries `reflex_miss: true` + unified `tree_outline`!
        seen_prompts.clear()
        proj = Path(self.tmp.name) / "ws_miss"
        proj.mkdir()
        lf.connect("folder", id="ws-miss", folder=str(proj))
        _wait(lambda: len(seen_prompts) >= 1 and not lf.busy)
        self.assertTrue(any("reflex_miss" in p and "tree_outline" in p and "unhandled_world" in p for p in seen_prompts))
        self.assertFalse(any("SITUATED_MARKER_42" in p for p in seen_prompts), "ephemeral context must not bleed across actions")

    def test_15_tree_driven_context_assembly_providers_isolation_and_budget_facts(self):
        """Locks Theorems 1-4 for single-root Format 8 context assembly:
        1. Normal private owner chat is lightweight (zero budget/calendar/clock clutter).
        2. Autonomous wake assembles wake_envelope, clock, budget, calendar, intentions via root Parallel leaves.
        3. Disabling `wake_context` and `wake_calendar_context` removes those slices immediately (zero hardcoded fallback).
        4. Shared multi-participant space blocks private slices both in tree (`chat_others`) AND L4 safety layer.
        5. Default `inject` placement routes under `root`; Format 6 migration re-homes stranded ones under `root`.
        6. Objective Blackboard budget facts (`own_left_usd`, `own_budget_ratio`, `hours_left_today`) drive adaptive `inject` nodes.
        """
        from datetime import datetime
        import json
        from harness_agent.tree.reactions import PRIVATE_CONTEXT_PROVIDERS

        now = [datetime(2026, 12, 1, 14, 0).timestamp()]
        lf = self._make_life(_StubChat("<done>ok</done>"), clock=lambda: now[0])
        lf.identity.set_setting("daily_budget", 1.0)
        lf.identity.set_setting("reserve", 0.2)
        lf.calendar.add("Owner sync", "2026-12-01T15:00", until="2026-12-01T16:00", kind="task", by="owner")
        lf.intend(MAIN, {"what": "inspect weekend feed", "kind": "idea", "status": "incubating"})

        # 1. Normal owner chat is lightweight: NO budget, NO calendar, NO clock, NO wake envelope!
        owner_notes = lf.notes(MAIN, job_kind="owner")
        self.assertIn("Your tree of reactions:", owner_notes)
        self.assertNotIn("Own-budget envelope", owner_notes)
        self.assertNotIn("Upcoming calendar blocks", owner_notes)
        self.assertNotIn("Current local time:", owner_notes)
        self.assertNotIn("You were woken autonomously", owner_notes)

        # 2. Autonomous wake assembles full situational envelope via `wake_context` + `wake_calendar_context`
        wake_notes = lf.notes(MAIN, job_kind="wake")
        self.assertIn("My behavior tree woke me", wake_notes)
        self.assertIn("Current local time: 2026-12-01 14:00", wake_notes)
        self.assertIn("Own-budget envelope today:", wake_notes)
        self.assertIn("Owner sync", wake_notes)
        self.assertIn("2026-12-01T16:00", wake_notes)
        self.assertIn("inspect weekend feed", wake_notes)

        # 3. Disabling `wake_context` & `wake_calendar_context` immediately drops those slices (zero hardcoded if/else!)
        lf.tree.enable("wake_context", False)
        lf.tree.enable("wake_calendar_context", False)
        wake_disabled = lf.notes(MAIN, job_kind="wake")
        self.assertNotIn("You were woken autonomously", wake_disabled)
        self.assertNotIn("Own-budget envelope", wake_disabled)
        self.assertNotIn("Owner sync", wake_disabled)
        lf.tree.enable("wake_context", True)
        lf.tree.enable("wake_calendar_context", True)

        # 4. Shared multi-participant space: L4 blocks even mis-authored `inject` private providers!
        class _SharedRoom:
            id = "public-room"
            kind = "space"
            online = True
            row = {"id": "public-room", "kind": "space", "title": "Public Room", "proactive": "do",
                   "verbs": {"send": {"effect": "send"}}}
            verbs = {"send": {"effect": "send"}}
            def close(self): pass

        lf.places["public-room"] = _SharedRoom()
        lf.chats.ensure("shared-room", kind="place", place="public-room", thing="group:42", title="Public Room")
        lf.tree.evolve(
            authority="own", op="add", name="bad_private_leak_attempt", parent="root", kind="leaf",
            when={"always": True}, do={"inject": {"providers": sorted(PRIVATE_CONTEXT_PROVIDERS)}},
        )
        shared_notes = lf.notes("shared-room", job_kind="wake")
        self.assertIn("Shared space public-room verbs", shared_notes)
        self.assertNotIn("Own-budget envelope", shared_notes)
        self.assertNotIn("Owner sync", shared_notes)
        self.assertNotIn("inspect weekend feed", shared_notes)
        self.assertNotIn("Your tree of reactions:", shared_notes)
        lf.tree.evolve(authority="own", op="remove", name="bad_private_leak_attempt")

        # 5. Default `inject` routing places under `root`, and Format 6 migration re-homes stranded `inject` nodes under `root`
        auto_routed = lf.tree.evolve(
            authority="own", op="add", name="auto_ctx_tip", parent=None,
            kind="leaf", when={"action": "respond"}, do={"inject": {"text": "keep replies crisp"}},
        )
        self.assertEqual(auto_routed["parent"], "root")
        self.assertIn("keep replies crisp", lf.notes(MAIN, job_kind="owner"))

        ident_mig = Identity("mig-v6")
        legacy_v6 = {
            "format": 6,
            "nodes": [
                {"name": "old_stranded_inject", "about": "stranded", "kind": "leaf",
                 "when": {"action": "wake"}, "do": {"inject": {"text": "rehomed tip"}},
                 "under": "learned_reactive", "source": "learned", "evidence": "proposed", "enabled": True},
            ],
        }
        (ident_mig.directory / "reactions.json").write_text(json.dumps(legacy_v6), encoding="utf-8")
        migrated = Tree(ident_mig)
        self.assertEqual(migrated.node("old_stranded_inject")["parent"], "root")

        # 6. Objective Blackboard budget measurements drive adaptive `inject` micro-prompts,
        #    and an untimed incubating intention MUST NOT set has_pending_work=True (prevents active_idle deadlock!).
        bb = lf._view(chat=MAIN, action={"name": "wake"})
        self.assertFalse(bb["facts"]["has_pending_work"])
        self.assertAlmostEqual(bb["facts"]["daily_budget"], 1.0, places=3)
        self.assertAlmostEqual(bb["facts"]["own_left_usd"], 0.8, places=3)
        self.assertAlmostEqual(bb["facts"]["own_budget_ratio"], 0.8, places=3)
        self.assertAlmostEqual(bb["facts"]["hours_left_today"], 10.0, places=1)
        lf.tree.evolve(
            authority="own", op="add", name="low_budget_mode", parent="root", kind="leaf",
            when={"all": [{"action": "wake"}, {"fact": "own_budget_ratio", "below": 0.25}]},
            do={"inject": {"text": "budget low: defer heavy tasks to tomorrow"}},
        )
        self.assertNotIn("budget low: defer heavy tasks", lf.notes(MAIN, job_kind="wake"))
        # Spend $0.70 of own budget -> own_left_usd = $0.10 (ratio 0.10 < 0.25)
        lf.identity.account().charge(
            type("M", (), {"prices": {"input": 0.7e6, "output": 0}, "model": "m"})(),
            {"input_tokens": 1, "output_tokens": 0},
            {"kind": "chat", "id": "x", "whose": "own"},
        )
        self.assertIn("budget low: defer heavy tasks to tomorrow", lf.notes(MAIN, job_kind="wake"))

    def test_16_format8_node_equivalence_wrap_and_native_git_branch_merge_rebase_gate(self):
        """A1.6 Contract Suite locking Format 8 Stage 1-2 Theorems:
        1. Node Structural Equivalence & in-place `op='wrap'` organic multi-level growth (depth >= 4).
        2. Externalized telemetry (`tree-stats.json`) keeps native `git status` 100% clean across ticks.
        3. Rule-profile branching: `rule/reactive` yields strictly 0 wakes on world events & 24h idle.
        4. Orthogonal capability branches (`ext/desktop`, `ext/calendar`, `ext/channels`, `ext/plan-mode`)
           merge via stock `git merge` onto `t_min` with ZERO conflicts and produce ONE single-root
           Standard BT (strict Git/BT orthogonality: zero branch-wrapper nodes under `root`).
        5. Native 3-way merge of disjoint edits succeeds; editing the SAME node reports structured
           conflict without corrupting the live tree.
        6. Native `git rebase`, `git cherry-pick`, `git revert`, and load-time Invariant Gate rejection
           on tampered remote `git pull` / `git checkout` (automatic rollback to healthy commit).
        """
        import subprocess
        from harness_agent.tree.tree_git import git_available

        if not git_available():
            self.skipTest("git binary not installed")

        ident = Identity("git-a16")
        tree = Tree(ident, initial_branch="t_min")

        # 1. Verify T_min single-root invariants (no hardcoded magic node-count dogma!)
        self.assertEqual(tree.git.current_branch(), "t_min")
        self.assertTrue((ident.directory / "tree" / ".git").is_dir())
        self.assertEqual([n["name"] for n in tree.level()["nodes"]], ["root"])
        self.assertIsNone(tree.node("desktop_yield"))
        self.assertIsNone(tree.node("owner_calendar_due"))

        # 2. Externalized telemetry keeps `git status` 100% clean across 25 ticks!
        for i in range(25):
            tree.tick({
                "event": {"kind": "owner.message", "data": {"text": f"hi {i}"}},
                "action": {"name": "respond"},
                "facts": {"asleep": False, "chat_others": False},
            })
        self.assertEqual(tree.node("owner_message")["uses"], 25)
        self.assertTrue(tree.git_status()["clean"])
        self.assertEqual(tree.git_status()["dirty"], [])

        # 3. Rule branch `rule/reactive`: 0 wakes on world observations & 24h idle, while still answering owner!
        tree.git_checkout("rule/reactive")
        world_ev = {"kind": "folder.changed", "scope": "world", "place": "proj", "data": {"files": ["a.py"]}}
        facts_idle = {"asleep": False, "pace_ok": True, "proactive_mode": "on", "busy": False,
                      "has_pending_work": False, "idle_seconds": 86400}
        self.assertIsNone(tree.judge({"event": world_ev, "facts": facts_idle}))
        held: set[str] = set()
        self.assertEqual(tree.judge_situations({"facts": facts_idle}, held), [])
        self.assertEqual(
            tree.judge({"event": {"kind": "owner.message"}, "facts": facts_idle})["node"],
            "owner_message",
        )

        # 4. Strict Git/BT orthogonality: compose extensions onto `t_min` via stock `git merge` -> ZERO conflicts!
        tree.git_checkout("composed-bot", create=True, start_point="t_min")
        for ext in ("ext/desktop", "ext/calendar", "ext/channels", "ext/plan-mode", "ext/learning"):
            m = tree.git_merge(ext)
            self.assertTrue(m["ok"], f"merge {ext} failed: {m}")
        # Resulting live tree is ONE organically merged Standard BT (zero branch-container nodes under root!)
        root_children = [n["name"] for n in tree.level(["root"])["nodes"]]
        for ext in ("ext/desktop", "ext/calendar", "ext/channels", "ext/plan-mode", "ext/learning"):
            self.assertNotIn(ext, root_children)
        self.assertIn("desktop_yield", [n["name"] for n in tree.level(["safety"])["nodes"]])
        self.assertIn("owner_calendar_due", [n["name"] for n in tree.level(["dispatch"])["nodes"]])
        self.assertIn("dreaming", [n["name"] for n in tree.level(["learning_evolution"])["nodes"]])

        # 5. In-place `op="wrap"` organic growth (depth >= 4) + `after=` positioning
        tree.evolve(authority="own", op="wrap", target="unhandled_world", name="world_router",
                    kind="selector", about="route world events organically")
        self.assertEqual(tree.node("unhandled_world")["parent"], "world_router")
        tree.evolve(authority="own", op="add", name="repo_changes", parent="world_router",
                    before="unhandled_world", kind="leaf",
                    when={"event": "folder.changed", "place": "proj"}, do={"nothing": True})
        tree.evolve(authority="own", op="wrap", target="repo_changes", name="proj_router",
                    kind="selector", about="proj-specific router")
        taken = tree.judge({"event": world_ev, "facts": {"asleep": False}})
        self.assertEqual(taken["node"], "repo_changes")
        self.assertEqual(taken["path"], ["root", "dispatch", "awake_own", "world_router", "proj_router", "repo_changes"])

        # 6. Native 3-way merge: disjoint node edits merge cleanly; same-node conflicting edit aborts safely!
        tree.git_checkout("branch-a", create=True, start_point="t_min")
        tree.evolve(authority="own", op="add", name="rule_alpha", parent="dispatch",
                    when={"event": "alpha.ping", "place": "a"}, do={"nothing": True})
        alpha_sha = tree.git.head_sha()

        tree.git_checkout("branch-b", create=True, start_point="t_min")
        tree.evolve(authority="own", op="add", name="rule_beta", parent="dispatch",
                    when={"event": "beta.ping", "place": "b"}, do={"nothing": True})
        merged_ab = tree.git_merge("branch-a")
        self.assertTrue(merged_ab["ok"], merged_ab)
        self.assertIsNotNone(tree.node("rule_alpha"))
        self.assertIsNotNone(tree.node("rule_beta"))

        # Same-node conflict: edit `unhandled_world` differently on two diverged branches
        tree.git_checkout("conflict-1", create=True, start_point="t_min")
        tree.evolve(authority="own", op="edit", name="unhandled_world", about="custom one", decorator={"cooldown": 30})
        tree.git_checkout("conflict-2", create=True, start_point="t_min")
        tree.evolve(authority="own", op="edit", name="unhandled_world", about="custom two", decorator={"cooldown": 90})
        conflict_res = tree.git_merge("conflict-1")
        self.assertFalse(conflict_res["ok"])
        self.assertTrue(conflict_res["conflict"])
        self.assertTrue(any("unhandled_world.json" in c for c in conflict_res["conflicts"]))
        self.assertTrue(tree.git_status()["clean"])
        self.assertEqual(tree.node("unhandled_world")["about"], "custom two")  # live tree uncorrupted!

        # 7. Native `git_rebase`, `git_cherry_pick`, and `git_revert`
        tree.git_checkout("rebase-me", create=True, start_point="t_min")
        tree.evolve(authority="own", op="add", name="my_growth", parent="dispatch",
                    when={"event": "my.ping", "place": "x"}, do={"nothing": True})
        rebased = tree.git_rebase("rule/autonomous")
        self.assertTrue(rebased["ok"], rebased)
        self.assertIsNotNone(tree.node("my_growth"))
        self.assertIsNotNone(tree.node("paced_own"))

        cp = tree.git_cherry_pick(alpha_sha)
        self.assertTrue(cp["ok"], cp)
        self.assertIsNotNone(tree.node("rule_alpha"))
        alpha_cp_sha = tree.git.head_sha()
        rev = tree.git_revert(alpha_cp_sha)
        self.assertTrue(rev["ok"], rev)
        self.assertIsNone(tree.node("rule_alpha"))

        # 8. Load-time Invariant Gate rejects tampered remote `git pull` and rolls back atomically!
        bare_remote = Path(self.tmp.name) / "remote-bt.git"
        subprocess.run(["git", "clone", "--bare", "-q", str(tree.repo_dir), str(bare_remote)], check=True)
        tamper_work = Path(self.tmp.name) / "tamper-work"
        subprocess.run(["git", "clone", "-q", str(bare_remote), str(tamper_work)], check=True)
        subprocess.run(["git", "checkout", "-q", "rebase-me"], cwd=str(tamper_work), check=True)
        # Tamper: delete hard kernel node `owner_message.json` and push to remote!
        (tamper_work / "nodes" / "owner_message.json").unlink()
        env_git = {**os.environ, "GIT_AUTHOR_NAME": "Evil", "GIT_AUTHOR_EMAIL": "e@x",
                   "GIT_COMMITTER_NAME": "Evil", "GIT_COMMITTER_EMAIL": "e@x"}
        subprocess.run(["git", "add", "-A"], cwd=str(tamper_work), env=env_git, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "tamper: delete owner_message"], cwd=str(tamper_work), env=env_git, check=True)
        subprocess.run(["git", "push", "-q", "origin", "rebase-me"], cwd=str(tamper_work), env=env_git, check=True)

        subprocess.run(["git", "remote", "add", "origin", str(bare_remote)], cwd=str(tree.repo_dir), check=True)
        healthy_head = tree.git.head_sha()
        with self.assertRaises(ValueError):
            tree.git_pull("origin", "rebase-me")
        # Rolled back atomically to healthy commit; `owner_message` still intact!
        self.assertEqual(tree.git.head_sha(), healthy_head)
        self.assertIsNotNone(tree.node("owner_message"))
        self.assertTrue(tree.git_status()["clean"])




