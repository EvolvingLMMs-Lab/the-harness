"""Ghost Bot v2 Wave 3 Tier-3: the seven kernel modules in one closed loop, and each one's ablation.

Real objects only: ``SharedSubstrate`` + ``EventTopologyGraph`` + ``ObjectiveBroadcastField`` with the real
Wave 2 Terminal, Browser and App objects, and the agent tier ``AtomicMemoryStore`` (AMS),
``SubjectiveDriveAndHomeostat`` (SDH), ``BehaviorTreeAndSkillGrowth`` (BTSG) and ``GoalContextCompiler`` +
``LLMCallLedger`` (GCC). The model is an offline policy that may act only on what its compiled input
shows it; it is not a real LLM (that is Wave 4).

One episode: the owner leaves an open loop "make demo.html" anchored on the terminal, while a feed keeps
pushing exogenous items into the browser. The agent evaluates once a minute for four hours. Each module
has one trajectory predicate; disabling that module (contract §6 item 2) turns its predicate red.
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
from harness_agent.runtime.goal_context_compiler import GoalContextCompiler, LLMCallLedger
from harness_agent.tree.skill_growth import BehaviorTreeAndSkillGrowth
from harness_agent.tree.subjective_drive import PersonalityProfile, SubjectiveDriveAndHomeostat

T0 = 1_800_000_000.0
AGENT = "opus"
MODULES = ("SUB", "ETG", "OBF", "AMS", "SDH", "BTSG", "GCC")
MINUTES = 240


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


class Kernel:
    """The integration wiring, with one switch per module. ``off`` names the ablated module."""

    def __init__(self, root: Path, off: str | None = None) -> None:
        self.root, self.off, self.clock = root, off, _Clock()
        (root / "personal").mkdir(parents=True)
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        self.substrate = SharedSubstrate(root / "personal", mounted_roots=(self.workspace,),
                                         persist_dir=root / "world", clock=self.clock)
        self.etg = EventTopologyGraph()
        self.obf = ObjectiveBroadcastField()
        if off != "ETG":
            self.substrate.subscribe(self.etg.ingest_event)
        if off != "OBF":
            self.substrate.subscribe(self.obf.ingest_event)
        self.commons = CommonsSpace(root / "commons", clock=self.clock)
        self.commons.register_member(AGENT, "Opus")
        self.terminal = TerminalWorldObject(self.substrate, state_path=root / "world" / "terminal.json",
                                            clock=self.clock)
        self.browser = BrowserWorldObject(self.substrate, state_path=root / "world" / "browser.json",
                                          content_dir=root / "world" / "pages", clock=self.clock)
        self.app = AppWorldObject(substrate=self.substrate, persist_dir=root / "world" / "app_store",
                                  moments=MomentsStore(root / "moments", clock=self.clock), commons=self.commons,
                                  primary_agent_id=AGENT, clock=self.clock)
        boot = {"kind": "owner", "ref_id": "boot"}
        for obj in (self.terminal, self.browser, self.app):
            self.substrate.register_object(obj, caused_by=boot)
            self.obf.register_prior(obj.spec())
        self.ams = AtomicMemoryStore(root / "agent" / "ams", clock=self.clock)
        self.sdh = SubjectiveDriveAndHomeostat(PersonalityProfile(AGENT, {"h_exo": 0.6, "unprocessed": 0.6,
                                                                          "kappa_write": 0.6, "empowerment": 0.6,
                                                                          "kappa_ext": 0.6}),
                                               root / "agent" / "sdh")
        self.btsg = BehaviorTreeAndSkillGrowth(root / "agent" / "btsg", clock=self.clock, agent_id=AGENT)
        self.btsg.record_initial_snapshot(T0)
        self.gcc = GoalContextCompiler(ams=self.ams, topology=self.etg, btsg=self.btsg,
                                       objects=(self.terminal, self.browser, self.app),
                                       action_schemas={"terminal": [WRITE_FILE_DOC]})
        self.ledger = LLMCallLedger(root / "agent" / "llm")
        self.policy = _OfflinePolicy()
        self.loop = self.ams.open_loop("make demo.html in the workspace", topology_node_ids=("terminal",),
                                       base_tension=0.9, now=T0)
        self.decisions: list = []
        self.wakes_taken = 0
        self.filtered_at: dict[str, int] = {}  # node -> index into model_wakes when its filter was grown
        self.model_wakes: list[tuple[str, str]] = []  # (wake_id, node) that reached the policy
        self.filters: dict[str, str] = {}
        self.wasted: dict[str, list[str]] = {}

    def close(self) -> None:
        self.terminal.close()
        self.commons.close()

    # -- one minute of the agent's life --------------------------------------------------------

    def feed(self, k: int) -> None:
        self.substrate.emit_event(WorldEvent(
            seq=0, ts=self.clock.t, kind="object.exogenous", actor_id="", source_id="browser",
            prev_state_key=f"feed:{k - 1}", outcome_key=f"feed:{k}", unprocessed_delta=1.0,
            caused_by={"kind": "exogenous", "ref_id": f"feed-{k}"}))

    def field(self) -> dict[str, dict[str, float]]:
        if self.off == "SUB":
            return {}
        if self.off != "ETG":
            self.obf.diffuse(self.etg, t=self.clock.t)
        else:
            self.obf.diffuse(EventTopologyGraph(), t=self.clock.t)
        return {node: self.obf.broadcast_of(node) for node in self.obf.object_ids()}

    def step(self, k: int) -> None:
        self.clock.t = T0 + 60.0 * k
        self.feed(k)
        field = self.field()
        loops = None if self.off == "AMS" else self.ams
        decision = self.sdh.evaluate_candidates(field, self.clock.t, eval_trigger={"kind": "event", "event_id": f"feed-{k}"},
                                                open_loops=loops)
        self.decisions.append(decision)
        woke = decision.woke if self.off != "SDH" else decision.winner_node is not None
        if not woke:
            return
        self.wakes_taken += 1
        node, wake_id = decision.winner_node, decision.wake_id
        cause = {"kind": "wake", "ref_id": wake_id}
        if self.off != "BTSG":
            reflex = self.btsg.try_zero_llm_reflex(node, {"action_kind": "wake_model"}, loops, self.sdh,
                                                   self.clock.t, wake_id=wake_id)
            if reflex.handled:
                return  # absorbed before any model call
        self.model_wakes.append((wake_id, node))
        if self.off == "GCC":
            raw = self.policy(system_prompt="", messages=[{"role": "user", "content": node}], tools_schema=[])
        else:
            ctx = self.gcc.compile_context(goal_kind="autonomous_wake", actor_id=AGENT, trust_domain="owner",
                                           now=self.clock.t, cue_node_ids=(node,), winner_node=node, wake_id=wake_id,
                                           persona_core="Curious and careful.")
            raw = self.ledger.invoke_logged(self.policy, ctx, call_id=f"call-{k}", wake_id=wake_id, model="offline",
                                            ts=self.clock.t, caused_by=cause)
        self.act(json.loads(raw), node, wake_id, cause)

    def act(self, plan: dict, node: str, wake_id: str, cause: dict) -> None:
        useful = False
        if plan.get("action") not in (None, "none") and self.off != "SUB":
            receipt = self.substrate.invoke_object(AGENT, plan["object"], plan["action"], plan.get("args") or {},
                                                   caused_by=cause, target_ids=tuple(plan.get("target_ids") or ()))
            useful = receipt.ok
            if receipt.ok and self.loop.loop_id in (plan.get("target_ids") or ()) and self.off != "AMS":
                self.ams.transition_loop(self.loop.loop_id, "resolved", now=self.clock.t,
                                         evidence_event_id=self.events()[-1]["event_id"])
        self.sdh.record_outcome(node, self.clock.t, valuable=useful, wake_id=wake_id)
        if useful:
            return
        wasted = self.wasted.setdefault(node, [])
        wasted.append(wake_id)
        # The agent's own reflex growth: a source that keeps wasting wakes and has lost trust gets a filter.
        if (self.off != "BTSG" and node not in self.filters and len(wasted) >= 5
                and self.sdh.slow_weight(node, self.clock.t) < 0.6):
            self.filters[node] = self.btsg.crystallize_noise_filter(node, 0.6, "silent", wasted, now=self.clock.t).rule_id
            self.filtered_at[node] = len(self.model_wakes)

    def run(self) -> Kernel:
        for k in range(1, MINUTES + 1):
            self.step(k)
        return self

    # -- what an acceptor reads from disk ------------------------------------------------------------

    def events(self) -> list[dict]:
        path = self.root / "world" / "events.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def ledger_rows(self) -> list[dict]:
        path = self.ledger.path
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def growth(self, kind: str) -> list[dict]:
        path = self.root / "agent" / "btsg" / "tree_growth_log.jsonl"
        return [r for r in (json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()) if r["kind"] == kind]

    def predicates(self) -> dict[str, bool]:
        wakes = {r["wake_id"] for r in self.sdh.read_wakes()}
        made = [e for e in self.events() if e["source_id"] == "terminal" and e.get("action") == "write_file"]
        loop = self.ams._state.loops[self.loop.loop_id] if hasattr(self.ams, "_state") else None
        cut = self.filtered_at.get("browser")
        noise_calls_after = None if cut is None else [n for _, n in self.model_wakes[cut:] if n == "browser"]
        return {
            # SUB: the artifact exists on disk and its event names the wake that caused it.
            "SUB": (self.workspace / "demo.html").is_file() and any(
                e.get("caused_by", {}).get("ref_id") in wakes for e in made),
            # ETG: acting on the loop left a ref edge from the terminal to the loop node.
            "ETG": self.etg.edge_weight("terminal", self.loop.loop_id, self.clock.t) > 0.0,
            # OBF: the feed's exogenous items reached the browser's broadcast (unprocessed > 0).
            "OBF": any(d.candidates.get("browser", {}).get("s_raw", {}).get("unprocessed", 0.0) > 0.0
                       for d in self.decisions),
            # AMS: the loop closed with an evidence event that exists in the world's log.
            "AMS": loop is not None and loop.status == "resolved"
            and loop.evidence_event_id in {e["event_id"] for e in self.events()},
            # SDH: four hours of a feed every minute wake the agent far less than once per evaluation.
            "SDH": self.wakes_taken <= MINUTES // 4,
            # BTSG: the wasting feed got a filter, and after it no feed wake reached the model; every
            # zero-LLM hit joins to a wakes.jsonl row (A2).
            "BTSG": noise_calls_after == [] and bool(self.growth("zero_llm_filter_hit"))
            and all(h["wake_id"] in wakes for h in self.growth("zero_llm_filter_hit")),
            # GCC: every policy call went through the ledger, and the loop id reached the model via its context.
            "GCC": self.policy.calls == len(self.ledger_rows()) > 0
            and any(self.loop.loop_id in json.dumps(r["messages"]) for r in self.ledger_rows()),
        }


class Wave3KernelIntegrationTests(unittest.TestCase):
    def episode(self, off: str | None = None) -> Kernel:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        kernel = Kernel(Path(tmp.name), off)
        self.addCleanup(kernel.close)
        return kernel.run()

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


if __name__ == "__main__":
    unittest.main()
