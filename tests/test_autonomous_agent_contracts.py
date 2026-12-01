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
from harness_agent import learning as learning_mod
from harness_agent import places as places_mod
from harness_agent import safety as safety_mod
from harness_agent.chats import MAIN
from harness_agent.life import IDLE_BASE_SECONDS, Life
from harness_agent.reactions import FORMAT, Tree
from harness_agent.state import Identity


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

    def test_01_endogenous_idle_backoff_restart_and_cutsets(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>nothing changed</done>")
        proj = Path(self.tmp.name) / "ws_idle"
        proj.mkdir()

        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-idle", folder=str(proj), ownership="self")
        place_chat = f"place-{row['id']}"
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)
        calls_after_connect = len(chat.calls)

        # Before IDLE_BASE_SECONDS elapses -> 0 idle wakes.
        now[0] += IDLE_BASE_SECONDS - 10
        lf._tick()
        time.sleep(0.1)
        self.assertEqual(len(chat.calls), calls_after_connect)

        # First idle pulse fires at +IDLE_BASE_SECONDS and doubles backoff to 2x.
        now[0] += 20
        lf._tick()
        _wait(lambda: len(chat.calls) > calls_after_connect and not lf.busy)
        self.assertEqual(lf._idle_backoff[place_chat]["interval"], IDLE_BASE_SECONDS * 2)
        self.assertEqual(lf._idle_backoff[place_chat]["streak"], 1)
        calls_after_idle1 = len(chat.calls)

        # At +IDLE_BASE_SECONDS (< 2x), must NOT wake yet (strictly monotonic backoff).
        now[0] += IDLE_BASE_SECONDS + 10
        lf._tick()
        time.sleep(0.1)
        self.assertEqual(len(chat.calls), calls_after_idle1)

        # Restart Life -> idle_backoff state persists and fires at 2x!
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0])
        self.assertEqual(lf2._idle_backoff[place_chat]["interval"], IDLE_BASE_SECONDS * 2)
        now[0] += IDLE_BASE_SECONDS
        lf2._tick()
        _wait(lambda: len(chat.calls) > calls_after_idle1 and not lf2.busy)
        self.assertEqual(lf2._idle_backoff[place_chat]["interval"], IDLE_BASE_SECONDS * 4)

        # Cut-set: asleep or paused_own strictly prevents world.idle wakes.
        calls_before_cut = len(chat.calls)
        lf2.pause_own(True)
        now[0] += IDLE_BASE_SECONDS * 10
        lf2._tick()
        time.sleep(0.1)
        self.assertEqual(len(chat.calls), calls_before_cut)

    def test_02_atomic_connect_proactive_off_and_do_workspace_authority(self):
        chat = _StubChat("should not wake")
        off_dir = Path(self.tmp.name) / "ws_off"
        off_dir.mkdir()
        lf = self._make_life(chat)
        row = lf.connect("folder", id="ws-off", folder=str(off_dir), proactive="off")
        time.sleep(0.15)
        self.assertEqual(places_mod.proactive(lf.identity, row), "off")
        self.assertEqual(len(chat.calls), 0, "connecting with proactive='off' must cause 0 autonomous LLM calls")

        # Authority-exact safety check: connected 'do' folder allows send/delete directly,
        # while publish/pay/learn/off/other remain strictly guarded.
        self.assertEqual(safety_mod.check(level="own", effect="send", place_kind="folder", proactive="do")[0], "allow")
        self.assertEqual(safety_mod.check(level="own", effect="delete", place_kind="folder", proactive="do")[0], "allow")
        self.assertEqual(safety_mod.check(level="own", effect="publish", place_kind="folder", proactive="do")[0], "approve")
        self.assertEqual(safety_mod.check(level="own", effect="send", place_kind="folder", proactive="learn")[0], "refuse")
        self.assertEqual(safety_mod.check(level="other", effect="send", place_kind="folder", proactive="do")[0], "refuse")

    def test_03_multi_lifecycle_incubating_intent_survives_dispatch_and_restart(self):
        now = [1_800_000_000.0]
        chat = _StubChat("<done>incubating</done>")
        proj = Path(self.tmp.name) / "ws_idea"
        proj.mkdir()
        lf = self._make_life(chat, clock=lambda: now[0])
        lf.connect("folder", id="ws-idea", folder=str(proj), ownership="self")
        _wait(lambda: not lf.busy)

        added = lf.intend(MAIN, {"what": "build log regression scanner", "kind": "idea", "status": "incubating", "place": "ws-idea"})
        self.assertIn("intended", added)
        intent_id = added["intended"]["id"]
        self.assertEqual(added["intended"]["status"], "incubating")
        self.assertIn("at", added["intended"])

        # Advance to due time -> dispatches to target place WITHOUT deleting incubating intent.
        now[0] += IDLE_BASE_SECONDS + 5
        lf._tick()
        _wait(lambda: not lf.busy)
        still = [r for r in lf.intentions if r.get("id") == intent_id]
        self.assertEqual(len(still), 1, "incubating intent must not vanish on dispatch")
        self.assertEqual(still[0]["status"], "active")

        # Restart -> intent persists cleanly and is visible in notes until completed/dropped.
        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat, clock=lambda: now[0])
        self.assertTrue(any(r.get("id") == intent_id for r in lf2.intentions))
        self.assertIn("build log regression scanner", lf2.notes(MAIN))

        done = lf2.intend(MAIN, {"op": "complete", "id": intent_id})
        self.assertEqual(done.get("complete"), intent_id)
        self.assertFalse(any(r.get("id") == intent_id for r in lf2.intentions))

    def test_04_first_contact_ownership_and_bidirectional_scoped_norms(self):
        chat = _StubChat("<done>ok</done>")
        w1 = Path(self.tmp.name) / "w1"
        w2 = Path(self.tmp.name) / "w2"
        w_user = Path(self.tmp.name) / "w_user"
        for d in (w1, w2, w_user):
            d.mkdir()
        lf = self._make_life(chat)
        lf.connect("folder", id="w1", folder=str(w1), ownership="self", title="W1")
        lf.connect("folder", id="w2", folder=str(w2), ownership="self", title="W2")
        lf.connect("folder", id="w-user", folder=str(w_user), ownership="user", title="UserRepo")
        _wait(lambda: not lf.busy)

        # 1. First-contact collaborator-owned workspace: read allowed, autonomous write refused until aligned.
        lf.levels["place-w-user"] = "own"
        self.assertEqual(lf.check("place-w-user", "read", place=lf.places["w-user"], effect="read")[0], "allow")
        verdict, reason = lf.check("place-w-user", "write", place=lf.places["w-user"], effect="change")
        self.assertEqual(verdict, "refuse")
        self.assertIn("first contact", reason)

        # Align UserRepo -> persists across restart and allows autonomous writes.
        lf.levels[MAIN] = "owner"
        res_align = lf.norm(MAIN, {"op": "align", "place": "UserRepo"})
        self.assertTrue(res_align.get("aligned"))
        self.assertEqual(lf.check("place-w-user", "write", place=lf.places["w-user"], effect="change")[0], "allow")

        # 2. Scoped norm on W1 blocks W1 writes without affecting W2, persists across restart, and lifts cleanly.
        res_set = lf.norm(MAIN, {"op": "set", "place": "W1", "mode": "no_autonomous_write", "rule": "do not edit W1 autonomously"})
        self.assertTrue(res_set.get("ok"))

        lf.close()
        self.lives.remove(lf)
        lf2 = self._make_life(chat)
        lf2.levels["place-w1"] = "own"
        lf2.levels["place-w2"] = "own"
        lf2.levels["place-w-user"] = "own"
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "refuse")
        self.assertEqual(lf2.check("place-w1", "read", place=lf2.places["w1"], effect="read")[0], "allow")
        self.assertEqual(lf2.check("place-w2", "write", place=lf2.places["w2"], effect="change")[0], "allow")
        self.assertEqual(lf2.check("place-w-user", "write", place=lf2.places["w-user"], effect="change")[0], "allow")

        # Lift norm on W1 -> bidirectional restoration.
        lf2.levels[MAIN] = "owner"
        lf2.norm(MAIN, {"op": "lift", "place": "W1"})
        self.assertEqual(lf2.check("place-w1", "write", place=lf2.places["w1"], effect="change")[0], "allow")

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

        # Advance past CONSOLIDATE_IDLE -> 0-LLM dream/distill runs even on ACP backend!
        now[0] += learning_mod.CONSOLIDATE_IDLE + 60.0
        lf2._tick()
        _wait(lambda: any(n.get("source") == "learned" for n in lf2.tree.data["nodes"]), timeout=10.0)
        _wait(lambda: not lf2.learning._dreaming, timeout=10.0)

        learned = [n for n in lf2.tree.data["nodes"] if n.get("source") == "learned" and n.get("enabled", True)]
        self.assertTrue(learned, "expected compiled 0-LLM learned BT node on ACP backend")

        # Post-compilation event hits learned BT node with 0 LLM calls and does not pile up in waiting.
        calls_before = len(chat.calls)
        now[0] += 200.0
        lf2.tell("feed", {"type": "ci.ping", "source": "bot", "data": {"ok": True, "seq": 99}})
        _wait(lambda: lf2.inbox.empty() and not (lf2.waiting.get("place-feed") or []), timeout=5.0)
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

        # 2. MAIN private recall finds project-scoped domain memory while public (private=False) stays blind.
        lf.identity.remember("krp_spec", "CHECKSUM = sum(ord(c) for c in KEY) % 97", source="place-lab",
                             expected=lf.identity.memory()["revision"], scope="project", place="lab")
        hits_main = lf.identity.recall("CHECKSUM KRP", chat="main", place=None, private=True)
        self.assertTrue(any(h["key"] == "krp_spec" for h in hits_main))
        hits_public = lf.identity.recall("CHECKSUM KRP", chat="grp-pub", place=None, private=False)
        self.assertEqual(hits_public, [])
        # Direct project isolation between two different projects remains intact.
        hits_other_proj = lf.identity.recall("CHECKSUM KRP", chat="place-other", place="other", private=True)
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
                when={"event": "ops.ping"}, do=None, under="learned_reactive",
            )
        with self.assertRaises(ValueError):
            lf.tree.evolve(
                authority="own", op="add", name="nested_match_rule",
                when={"event": "ops.ping", "match": {"data": {"ok": True}}},
                do={"nothing": True}, under="learned_reactive",
            )

        # 3. Regression: exact snapshot self-echo suppresses agent's own write, while an external edit wakes immediately.
        proj = Path(self.tmp.name) / "ws_echo"
        proj.mkdir()
        target = proj / "a.py"
        target.write_text("x = 1\n", encoding="utf-8")
        lf.connect("folder", id="ws-echo", folder=str(proj), ownership="self")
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

    def test_07_host_bridge_task_step_does_not_reset_idle_backoff(self):
        from types import SimpleNamespace

        now = [time.time()]
        chat = _StubChat("<done>quiet</done>")
        proj = Path(self.tmp.name) / "ws_bridge_idle"
        proj.mkdir()

        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-bridge-idle", folder=str(proj), ownership="self")
        place_chat = f"place-{row['id']}"
        _wait(lambda: len(chat.calls) >= 1 and not lf.busy)

        lf._reset_idle_backoff(place_chat, now=now[0])
        started = time.time() - 0.1
        # Simulate a stale/raw ACP task_step for harness-host end_turn_silent during a silent idle wake.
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
            "data": {"streak": 0, "interval": IDLE_BASE_SECONDS},
        }
        job = SimpleNamespace(data={"node": "idle_recheck"})

        decision = lf._record_wake_trace(place_chat, job, [idle_ev], None, started)
        self.assertEqual(decision, "silent_done")
        self.assertEqual(lf._idle_backoff[place_chat]["streak"], 1)
        self.assertEqual(lf._idle_backoff[place_chat]["interval"], IDLE_BASE_SECONDS * 2)
        recent_trace = lf.compiler.trace.read()[-1]
        self.assertEqual(recent_trace["decision"], "silent_done")
        self.assertEqual(recent_trace["skills_used"], [])

        # A real external skill during a world.idle wake MUST still mark acted and reset backoff.
        time.sleep(0.02)
        started2 = time.time()
        lf.chats.record(place_chat, "task_step", kind="skill", skill="edit", status="done")
        decision2 = lf._record_wake_trace(place_chat, job, [idle_ev], None, started2)
        self.assertEqual(decision2, "acted")
        self.assertEqual(lf._idle_backoff[place_chat]["streak"], 0)
        self.assertEqual(lf._idle_backoff[place_chat]["interval"], IDLE_BASE_SECONDS)

    def test_08_project_open_folder_infers_user_ownership_for_nonempty_repos(self):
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

        self.assertEqual(places_mod.ownership(row_existing), "user")
        self.assertFalse(places_mod.is_aligned(row_existing))
        self.assertEqual(places_mod.ownership(row_empty), "self")
        self.assertTrue(places_mod.is_aligned(row_empty))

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
                    idx = self._step
                    self._step += 1
                last_user = str(messages[-1].get("content") or "") if messages else ""
                # Ignore initial place.connected cleanly
                if "place.connected" in last_user:
                    return ChatReply(text="<done>connected</done>", usage=dict(USAGE))
                if "drop1.txt" in last_user and "The program ended" not in last_user:
                    code_block = (
                        "<python>\n"
                        f"r1 = life.learn_skill(name='normalize_drop', description='uppercase dropped file', "
                        f"body='Normalizes raw drop into out/', code={skill_code!r}, test={skill_test!r})\n"
                        "r2 = life.run_skill(name='normalize_drop', event={'data': {'file': 'raw/drop1.txt'}})\n"
                        "print('LEARN:', r1.get('learned'), 'RUN:', r2.get('end'))\n"
                        "</python>"
                    )
                    return ChatReply(text=code_block, usage=dict(USAGE))
                if "drop2.txt" in last_user and "The program ended" not in last_user:
                    code_block = (
                        "<python>\n"
                        "r = life.run_skill(name='normalize_drop', event={'data': {'file': 'raw/drop2.txt'}})\n"
                        "print('RUN2:', r.get('end'))\n"
                        "</python>"
                    )
                    return ChatReply(text=code_block, usage=dict(USAGE))
                return ChatReply(text="<done>handled</done>", usage=dict(USAGE))

        chat = _ScriptedMasteryChat()
        lf = self._make_life(chat, clock=lambda: now[0])
        row = lf.connect("folder", id="ws-skill", folder=str(proj), ownership="self")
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
        (proj / "raw" / "drop1.txt").write_text("alpha\n", encoding="utf-8")
        now[0] += 200.0
        lf.tell("ws-skill", {"type": "batch.drop", "source": "feed", "data": {"file": "raw/drop1.txt"}})
        _wait(lambda: (proj / "out" / "drop1.txt").exists() and not lf.busy, timeout=15.0)
        self.assertEqual((proj / "out" / "drop1.txt").read_text(encoding="utf-8").strip(), "ALPHA")

        # Event 2: agent executes learned skill again via life.run_skill
        (proj / "raw" / "drop2.txt").write_text("beta\n", encoding="utf-8")
        now[0] += 200.0
        lf.tell("ws-skill", {"type": "batch.drop", "source": "feed", "data": {"file": "raw/drop2.txt"}})
        _wait(lambda: (proj / "out" / "drop2.txt").exists() and not lf.busy, timeout=15.0)
        self.assertEqual((proj / "out" / "drop2.txt").read_text(encoding="utf-8").strip(), "BETA")

        # Idle consolidation organically compiles {"skill": "normalize_drop"} into Behavior Tree
        now[0] += learning_mod.CONSOLIDATE_IDLE + 60.0
        lf._tick()
        _wait(
            lambda: any(
                n.get("source") == "learned" and isinstance(n.get("do"), dict) and n["do"].get("skill") == "normalize_drop"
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
        _wait(lambda: (proj / "out" / "drop3.txt").exists(), timeout=15.0)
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

        # 2. Advance clock past REVIEW_QUIET -> ACP quiet review fires on existing resident session
        now[0] += learning_mod.REVIEW_QUIET + 30.0
        lf._tick()
        _wait(lambda: chat.review_turns >= 1 and not lf.busy and lf.learning._reviewing == 0, timeout=15.0)

        # Must emit 0 additional visible reply bubbles and must NOT re-queue an infinite review loop
        replies_after_review = [r for r in lf.chats.read(MAIN) if r.get("event") == "reply"]
        self.assertEqual(len(replies_after_review), len(replies_before_review), "ACP quiet review must emit 0 visible replies")
        self.assertNotIn(MAIN, lf.learning.reviews, "ACP quiet review must not re-schedule itself infinitely")
        reviews_so_far = chat.review_turns
        now[0] += learning_mod.REVIEW_QUIET * 4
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


