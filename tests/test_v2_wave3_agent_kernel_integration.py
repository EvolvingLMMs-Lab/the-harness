"""Ghost Bot v2 Wave 3 Tier-3: the seven kernel modules in one closed loop, and each one's ablation.

Real objects only: ``SharedSubstrate`` + ``EventTopologyGraph`` + ``ObjectiveBroadcastField`` with the real
Wave 2 Terminal, Browser and App objects, and the agent tier ``AtomicMemoryStore`` (AMS),
``SubjectiveDriveAndHomeostat`` (SDH), ``BehaviorTreeAndSkillGrowth`` (BTSG) and ``GoalContextCompiler`` +
``LLMCallLedger`` (GCC). The model is an offline policy that may act only on what its compiled input
shows it; it is not a real LLM (that is Wave 4).

The wiring itself is ``harness_agent.runtime.agent_kernel.AgentKernel``; this file is its driver and judge.
One episode: the owner leaves an open loop "make demo.html" anchored on the terminal, while a feed pushes
an exogenous item into the browser every minute for four hours. The agent evaluates on each arrival and at
each threshold crossing its last evaluation scheduled. Each module has one trajectory predicate; disabling
that module (contract §6 item 2) turns its predicate red. The other tests read the records fable's
acceptance reads (dispatch 15:09 §5): model calls only through the ledger, causes on every evaluation and
action, filtered sources costing no wake, skill reuse caused by its wake, owner replies, and the cold start.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/app", "packages/browser", "packages/external-agents",
             "packages/workspace", "tests"):
    _p = str(REPO / _sub)
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness_agent.memory.atomic_memory import AtomicMemoryStore
from harness_agent.places.app_object import AppWorldObject
from harness_agent.places.browser_object import BrowserWorldObject
from harness_agent.places.commons import CommonsSpace
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.moments import MomentsStore
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_substrate import SharedSubstrate, WorldEvent
from harness_agent.runtime.agent_kernel import MODULES, AgentKernel
from harness_agent.runtime.goal_context_compiler import (
    GoalContextCompiler,
    LLMCallLedger,
)
from harness_agent.tree.skill_growth import BehaviorTreeAndSkillGrowth
from harness_agent.tree.subjective_drive import (
    PersonalityProfile,
    SubjectiveDriveAndHomeostat,
)

T0 = 1_800_000_000.0
AGENT = "opus"
MINUTES = 240
DUE_LATENCY_S = 0.5
COLD_START_HOURS = [10, 2, 0, 0]  # model wakes per hour; from hour 3 the filtered sources are absorbed at no wake


class _Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


class _OfflinePolicy:
    """Stands in for the model. It sees only system_prompt, messages and tools_schema, counts its own
    calls (the independent adapter count of astra #843), and acts only on what that input shows it: it
    writes demo.html when the focus is the terminal, an open loop is in its context and write_file is
    among the tools it was given."""

    def __init__(self) -> None:
        self.calls = 0

    @staticmethod
    def _records(messages):
        for message in messages:
            try:
                data = json.loads(message.get("content", ""))
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict):
                yield data

    def __call__(self, *, system_prompt, messages, tools_schema) -> str:
        self.calls += 1
        records = list(self._records(messages))
        focus = next((r.get("winner_node") for r in records if r.get("winner_node")), None)
        loops = [loop["loop_id"] for r in records for loop in r.get("loops", ()) if loop.get("status") == "open"]
        tools = {t.get("name") for t in tools_schema if isinstance(t, dict)}
        roots = [root for r in records for root in r.get("views", {}).get("terminal", {}).get("mounted_roots", ())]
        if focus == "terminal" and loops and roots and "write_file" in tools:
            target = Path(url2pathname(urlparse(roots[0]).path.lstrip("/") if os.name == "nt" else urlparse(roots[0]).path))
            return json.dumps({"object": "terminal", "action": "write_file",
                               "args": {"path": str(target / "demo.html"), "content": "<p>demo</p>"},
                               "target_ids": loops[:1]})
        return json.dumps({"action": "none"})


WRITE_FILE_DOC = {"name": "write_file", "description": "Write a text file inside an authorized root.",
                  "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                                                                  "content": {"type": "string"}}}}


def _wasting_source_policy(node: str, wasted: tuple, slow_weight: float) -> float | None:
    """The episode's own growth rule: five wasted wakes and lost trust earn a source a filter."""
    return 0.6 if len(wasted) >= 5 and slow_weight < 0.6 else None


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


class Episode:
    """Builds the real objects and modules, hands them to ``AgentKernel`` and drives the clock."""

    def __init__(self, root: Path, off: str | None = None, *, minutes: int = MINUTES) -> None:
        self.root, self.off, self.minutes, self.clock = root, off, minutes, _Clock()
        (root / "personal").mkdir(parents=True)
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.substrate = SharedSubstrate(root / "personal", mounted_roots=(self.workspace,),
                                         persist_dir=root / "world", clock=self.clock)
        self.etg = EventTopologyGraph()
        self.obf = ObjectiveBroadcastField()
        self.commons = CommonsSpace(root / "commons", clock=self.clock)
        self.commons.register_member(AGENT, "Opus")
        self.terminal = TerminalWorldObject(self.substrate, state_path=root / "world" / "terminal.json",
                                            clock=self.clock)
        self.browser = BrowserWorldObject(self.substrate, state_path=root / "world" / "browser.json",
                                          content_dir=root / "world" / "pages", clock=self.clock)
        self.app = AppWorldObject(substrate=self.substrate, persist_dir=root / "world" / "app_store",
                                  moments=MomentsStore(root / "moments", clock=self.clock), commons=self.commons,
                                  primary_agent_id=AGENT, clock=self.clock)
        self.ams = AtomicMemoryStore(root / "agent" / "ams", clock=self.clock)
        self.sdh = SubjectiveDriveAndHomeostat(PersonalityProfile(AGENT, {"h_exo": 0.6, "unprocessed": 0.6,
                                                                          "kappa_write": 0.6, "empowerment": 0.6,
                                                                          "kappa_ext": 0.6}),
                                               root / "agent" / "sdh")
        self.btsg = BehaviorTreeAndSkillGrowth(root / "agent" / "btsg", clock=self.clock, agent_id=AGENT)
        self.btsg.record_initial_snapshot(T0)
        objects = (self.terminal, self.browser, self.app)
        self.gcc = GoalContextCompiler(ams=self.ams, topology=self.etg, btsg=self.btsg, objects=objects,
                                       action_schemas={"terminal": [WRITE_FILE_DOC]})
        self.ledger = LLMCallLedger(root / "agent" / "llm")
        self.policy = _OfflinePolicy()
        self.kernel = AgentKernel(agent_id=AGENT, substrate=self.substrate, topology=self.etg, field=self.obf,
                                  ams=self.ams, sdh=self.sdh, btsg=self.btsg, gcc=self.gcc, ledger=self.ledger,
                                  model=self.policy, model_name="offline", persona_core="Curious and careful.",
                                  clock=self.clock, disabled=() if off is None else (off,),
                                  filter_policy=_wasting_source_policy)
        boot = {"kind": "owner", "ref_id": "boot"}
        for obj in objects:
            self.kernel.register(obj, caused_by=boot)
        self.loop = self.ams.open_loop("make demo.html in the workspace", topology_node_ids=("terminal",),
                                       base_tension=0.9, now=T0)
        self.due_evaluations = 0
        self.woken = 0  # evaluations the kernel acted on as wakes (with SDH off, rows still say silent)

    def close(self) -> None:
        self.terminal.close()
        self.commons.close()

    def feed(self, k: int) -> WorldEvent:
        return self.substrate.emit_event(WorldEvent(
            seq=0, ts=self.clock.t, kind="object.exogenous", actor_id="", source_id="browser",
            prev_state_key=f"feed:{k - 1}", outcome_key=f"feed:{k}", unprocessed_delta=1.0,
            caused_by={"kind": "exogenous", "ref_id": f"feed-{k}"}))

    def run(self) -> Episode:
        for k in range(1, self.minutes + 1):
            arrival = T0 + 60.0 * k
            # Threshold crossings the last evaluation scheduled, if they come before the next arrival.
            # A host timer fires a little after the scheduled time, so scheduled_at and ts differ in the row.
            while (due := self.kernel.due()) is not None and due[0] + DUE_LATENCY_S < arrival:
                self.clock.t = due[0] + DUE_LATENCY_S
                self.woken += self.kernel.on_due(self.clock.t).woke
                self.due_evaluations += 1
            self.clock.t = arrival
            self.woken += self.kernel.on_event(self.feed(k).event_id, arrival).woke
        return self

    # -- what an acceptor reads from disk ------------------------------------------------------------

    def events(self) -> list[dict]:
        return _jsonl(self.root / "world" / "events.jsonl")

    def wakes(self) -> list[dict]:
        return self.sdh.read_wakes()

    def ledger_rows(self) -> list[dict]:
        return _jsonl(self.ledger.path)

    def ledger_starts(self) -> list[dict]:
        return _jsonl(self.ledger.starts_path)

    def growth(self, kind: str) -> list[dict]:
        return [r for r in _jsonl(self.root / "agent" / "btsg" / "tree_growth_log.jsonl") if r["kind"] == kind]

    def reflex_wake_ids(self) -> set[str]:
        return {r["wake_id"] for kind in ("zero_llm_filter_hit", "skill_reused", "boundary_block")
                for r in self.growth(kind)}

    def predicates(self) -> dict[str, bool]:
        wakes = self.wakes()
        wake_ids = {r["wake_id"] for r in wakes}
        made = [e for e in self.events() if e["source_id"] == "terminal" and e.get("action") == "write_file"]
        loop = self.ams._state.loops[self.loop.loop_id]
        filters = [r for r in self.growth("noise_filter_crystallized") if r["source_id"] == "browser"]
        handled = self.reflex_wake_ids()
        noise_to_model_after = None if not filters else [
            r for r in wakes if r["decision"] == "wake_model" and r["winner_node"] == "browser"
            and r["ts"] > filters[0]["ts"] and r["wake_id"] not in handled]
        hits = self.growth("zero_llm_filter_hit")
        return {
            # SUB: the artifact exists on disk and its event names the wake that caused it.
            "SUB": (self.workspace / "demo.html").is_file() and any(
                e.get("caused_by", {}).get("ref_id") in wake_ids for e in made),
            # ETG: acting on the loop left a ref edge from the terminal to the loop node.
            "ETG": self.etg.edge_weight("terminal", self.loop.loop_id, self.clock.t) > 0.0,
            # OBF: the feed's exogenous items reached the browser's broadcast (unprocessed > 0).
            "OBF": any(r["candidates"].get("browser", {}).get("s_raw", {}).get("unprocessed", 0.0) > 0.0
                       for r in wakes),
            # AMS: the loop closed with an evidence event that exists in the world's log.
            "AMS": loop.status == "resolved" and loop.evidence_event_id in {e["event_id"] for e in self.events()},
            # SDH: four hours of a feed every minute wake the model far less than once per arrival.
            "SDH": self.woken <= self.minutes // 4,
            # BTSG: the wasting feed got a filter, after it no feed wake reached the model, and every
            # zero-LLM hit joins to a wakes.jsonl row (A2).
            "BTSG": noise_to_model_after == [] and bool(hits) and all(h["wake_id"] in wake_ids for h in hits),
            # GCC: every policy call went through the ledger, and the loop id reached the model via its context.
            "GCC": self.policy.calls == len(self.ledger_rows()) > 0
            and any(self.loop.loop_id in json.dumps(r["messages"]) for r in self.ledger_rows()),
        }


class Wave3KernelIntegrationTests(unittest.TestCase):
    def build(self, off: str | None = None, **kw) -> Episode:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        episode = Episode(Path(tmp.name), off, **kw)
        self.addCleanup(episode.close)
        return episode

    def episode(self, off: str | None = None) -> Episode:
        return self.build(off).run()

    def test_full_kernel_meets_every_predicate(self) -> None:
        k = self.episode()
        self.assertEqual(k.predicates(), dict.fromkeys(MODULES, True))
        # A3 on the model path: the artifact's event carries the wake as its cause.
        made = [e for e in k.events() if e["source_id"] == "terminal" and e.get("action") == "write_file"]
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0]["caused_by"]["kind"], "wake")
        self.assertIn(k.loop.loop_id, made[0]["target_ids"])

    def test_each_ablation_turns_its_own_predicate_red(self) -> None:
        for module in MODULES:
            with self.subTest(off=module):
                self.assertFalse(self.episode(module).predicates()[module])

    def test_model_calls_only_through_the_ledger_each_with_its_wake(self) -> None:
        """Trace 1 and 2: one ledger row and one start record per adapter call, each joined to its wake."""
        k = self.episode()
        rows, starts = k.ledger_rows(), k.ledger_starts()
        by_id = {r["wake_id"]: r for r in k.wakes()}
        self.assertEqual(k.policy.calls, len(rows))
        self.assertEqual([r["call_id"] for r in rows], [r["call_id"] for r in starts])
        for row in rows:
            with self.subTest(call=row["call_id"]):
                self.assertEqual(row["caused_by"], {"kind": "wake", "ref_id": row["wake_id"]})
                self.assertEqual(by_id[row["wake_id"]]["decision"], "wake_model")
                self.assertNotIn(row["wake_id"], k.reflex_wake_ids())
        # Every wake that reached the model has exactly one call; reflex-handled wakes have none.
        model_wakes = [w for w, r in by_id.items() if r["decision"] == "wake_model" and w not in k.reflex_wake_ids()]
        self.assertCountEqual(model_wakes, [r["wake_id"] for r in rows])

    def test_every_evaluation_names_a_real_cause(self) -> None:
        """Trace 3: an event trigger names a logged event; a threshold crossing names the row that scheduled it."""
        k = self.episode()
        events = {e["event_id"] for e in k.events()}
        rows = k.wakes()
        by_id = {r["wake_id"]: r for r in rows}
        crossings = [r for r in rows if r["eval_trigger"]["kind"] == "threshold_crossing"]
        self.assertTrue(crossings)
        self.assertEqual(len(crossings), k.due_evaluations)  # one row per evaluation
        for row in rows:
            trigger = row["eval_trigger"]
            with self.subTest(wake=row["wake_id"]):
                if trigger["kind"] == "event":
                    self.assertIn(trigger["event_id"], events)
                else:
                    self.assertEqual(trigger["kind"], "threshold_crossing")
                    origin = by_id[trigger["from_wake_id"]]
                    self.assertEqual(trigger["scheduled_at"], origin["next_wakeup_time"])
                    self.assertLess(origin["ts"], row["ts"])
                    self.assertGreaterEqual(row["ts"], trigger["scheduled_at"])

    def test_every_row_names_the_field_it_read(self) -> None:
        """fable #884: rows carry the shared field's snapshot hash; rows with the same hash read the same field."""
        k = self.episode()
        rows = k.wakes()
        self.assertTrue(all(len(r.get("field_hash", "")) == 64 for r in rows))
        by_hash: dict[str, dict] = {}
        for r in rows:
            first = by_hash.setdefault(r["field_hash"], r)
            self.assertEqual({v: c["s_raw"] for v, c in r["candidates"].items()},
                             {v: c["s_raw"] for v, c in first["candidates"].items()})

    def test_a_filtered_source_costs_no_wake_and_does_not_crowd_out_the_rest(self) -> None:
        """Trace 5 (fable #867): filter hits join to zero_llm_reflex rows, never to wake_model rows; a hit
        happens only when no real source was at the threshold; and absorbing costs the homeostat nothing."""
        k = self.episode()
        rows = k.wakes()
        by_id = {r["wake_id"]: r for r in rows}
        hits = k.growth("zero_llm_filter_hit")
        self.assertTrue(hits)
        filtered = {h["node_id"] for h in hits}
        for hit in hits:
            row = by_id[hit["wake_id"]]
            with self.subTest(wake=hit["wake_id"]):
                self.assertEqual(row["decision"], "zero_llm_reflex")
                self.assertEqual(row["winner_node"], hit["node_id"])
                real = [c["drive"] for v, c in row["candidates"].items() if v not in filtered]
                self.assertTrue(all(d < row["gamma_t"] for d in real), real)  # nothing real was crowded out
                following = rows[rows.index(row) + 1] if rows.index(row) + 1 < len(rows) else None
                if following is not None and following["ts"] == row["ts"]:
                    self.assertEqual(following["lambda_t"], row["lambda_t"])
        # The homeostat counted exactly the wakes that reached the model or a skill, none of the hits.
        self.assertEqual(k.sdh.dynamics._eq.wake_count, sum(r["decision"] == "wake_model" for r in rows))

    def test_skill_reuse_acts_through_the_world_caused_by_its_wake(self) -> None:
        """Trace 4 (A3): a reused skill's object call carries the wake as its cause and calls no model."""
        k = self.build(minutes=0)
        now = T0 + 1.0
        k.clock.t = now
        target = str(k.workspace / "reused.html")

        def emit(event_id, source, action, ok, cause, code=None, uris=()):
            data = {} if code is None else {"exit_code": code}
            return k.substrate.emit_event(WorldEvent(
                seq=0, ts=now, kind="object.invoked", actor_id=AGENT, source_id=source, event_id=event_id,
                action=action, caused_by=cause, uris=uris, payload={"receipt": {"ok": ok, "data": data}, "data": data}))

        emit("try-1", "terminal", "write_file", False, {"kind": "wake", "ref_id": "wake-earlier"}, code=2)
        emit("look-1", "browser", "open", True, {"kind": "event", "ref_id": "try-1"}, uris=("https://example.org/fix",))
        emit("try-2", "terminal", "write_file", True, {"kind": "event", "ref_id": "look-1"}, code=0)
        skill = k.btsg.crystallize_skill(
            "write the page", {"node_id": "terminal"},
            [{"object": "terminal", "action": "write_file", "args": {"path": target, "content": "<p>again</p>"}}],
            ["try-1", "look-1", "try-2"], now=now)
        turn = k.kernel.on_schedule("check-in", "owner", now)
        row = turn.rows[-1]
        self.assertEqual((row.decision, row.winner_node), ("wake_model", "terminal"))
        self.assertEqual((turn.reflex.action, turn.reflex.skill_id), ("skill_reuse", skill.skill_id))
        self.assertFalse(turn.model_called)
        self.assertEqual(k.policy.calls, 0)
        self.assertEqual(k.ledger_rows(), [])
        self.assertTrue(Path(target).is_file())
        made = [e for e in k.events() if e["source_id"] == "terminal" and e.get("caused_by", {}).get("kind") == "wake"
                and e["caused_by"]["ref_id"] == row.wake_id]
        self.assertEqual(len(made), 1)
        self.assertEqual([r["wake_id"] for r in k.growth("skill_reused")], [row.wake_id])
        self.assertEqual(row.eval_trigger, {"kind": "schedule", "schedule_id": "check-in", "schedule_creator": "owner"})

    def test_owner_reply_goes_through_the_ledger_caused_by_the_owner(self) -> None:
        """Trace 1, owner path: the reply is the owner's, carries no wake and still has a start record."""
        k = self.build(minutes=0)
        k.clock.t = T0 + 5.0
        reply = k.kernel.owner_message("how was the afternoon?", message_id="msg-1", now=T0 + 5.0)
        self.assertEqual(json.loads(reply), {"action": "none"})
        (row,) = k.ledger_rows()
        self.assertEqual((row["goal_kind"], row["wake_id"]), ("casual_chat", None))
        self.assertEqual(row["caused_by"], {"kind": "owner", "ref_id": "msg-1"})
        self.assertIn("how was the afternoon?", json.dumps(row["messages"]))
        self.assertEqual([r["call_id"] for r in k.ledger_starts()], [row["call_id"]])
        self.assertEqual(k.wakes(), [])  # answering the owner is not a wake evaluation

    def test_a_state_write_failure_strands_the_wake_without_a_model_call(self) -> None:
        """fable #906: SDH journals the row, then its state write fails. The kernel calls no model, retries
        nothing, and names the stranded wake in kernel_incidents.jsonl; the next evaluation works."""
        import harness_agent.tree.subjective_drive as sdh_mod

        k = self.build(minutes=0)
        k.clock.t = T0 + 1.0
        real = sdh_mod.atomic_write
        sdh_mod.atomic_write = lambda *a, **kw: (_ for _ in ()).throw(OSError("disk full"))
        try:
            turn = k.kernel.on_schedule("check-in", "owner", T0 + 1.0)
        finally:
            sdh_mod.atomic_write = real
        self.assertIsInstance(turn.error, OSError)
        self.assertFalse(turn.model_called)
        self.assertEqual((k.policy.calls, k.ledger_rows(), k.ledger_starts()), (0, [], []))
        (row,) = k.wakes()
        self.assertEqual(row["decision"], "wake_model")
        (incident,) = _jsonl(k.root / "agent" / "sdh" / "kernel_incidents.jsonl")
        self.assertEqual((incident["wake_id"], incident["decision"], incident["handled"]),
                         (row["wake_id"], "wake_model", "model_not_called"))
        k.clock.t = T0 + 120.0
        after = k.kernel.on_schedule("check-in-2", "owner", T0 + 120.0)
        self.assertIsNone(after.error)
        self.assertNotEqual(after.rows[-1].wake_id, row["wake_id"])

    def test_one_memory_store_serves_drive_and_compiler(self) -> None:
        """Trace 7 (W3A note): the agent's drive and its compiler read the same AMS instance."""
        k = self.build(minutes=0)
        self.assertIs(k.gcc._ams, k.kernel.ams)
        self.assertIs(k.kernel.ams, k.ams)

    def test_cold_start_first_hour(self) -> None:
        """Trace 6: report the first hour's model wakes against the cap; pinned so a change shows up."""
        k = self.episode()
        rows = k.wakes()
        first = sum(r["decision"] == "wake_model" and r["ts"] < T0 + 3600.0 for r in rows)
        later = [sum(r["decision"] == "wake_model" and T0 + h * 3600.0 <= r["ts"] < T0 + (h + 1) * 3600.0 for r in rows)
                 for h in range(1, MINUTES // 60)]
        cap = rows[0]["lambda_cap"] * 3600.0
        sys.stderr.write(f"\n[cold start] model wakes per hour {[first, *later]} (cap {cap:.1f}/h)\n")
        self.assertEqual([first, *later], COLD_START_HOURS)


if __name__ == "__main__":
    unittest.main()
