"""Layer 6 verification tests: App pluggable task policies, target-link resolution & lazy
re-bind, multi-participant isolation, and zero-task Agent independence (spec 6.2, 2.2, 2.3).

Runs against real `HostServer` instances on ephemeral loopback ports with isolated
temporary directories and real B4/B5 `AgentWorldRuntime` instances. Never touches
port 8781 or user home directories.
"""

from __future__ import annotations

import ast
import copy
import http.client
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Mapping
import unittest
import urllib.error
import urllib.request

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "avatar"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "packages" / "workspace"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.app_services.task_policies import (
    BountyOnlyTaskPolicy,
    DeclarativePackTaskPolicy,
    NullTaskPolicy,
    evaluate_condition,
    validate_condition,
)
from harness.host.http import Server as HostServer
from harness_agent.world import (
    TASK_LINK_CHILD_NAME,
    AgentWorldRuntime,
    AppClient,
    ModelCall,
    ModelOutput,
    PathError,
)


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any, dict[str, str]]:
    hdrs: dict[str, str] = {}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            ct = resp.headers.get("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if "application/json" in ct else raw
            return int(resp.status), parsed, dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            parsed = raw.decode("utf-8", errors="replace")
        return int(exc.code), parsed, dict(exc.headers.items())


def _path_exists(rt: AgentWorldRuntime, path: str) -> bool:
    try:
        return rt.world.resolve_path(path) is not None
    except PathError:
        return False


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    caller_path: str,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
):
    caller_id = rt.world.resolve_path(caller_path)
    target_id = rt.world.resolve_path(target_path)
    assert caller_id is not None and target_id is not None
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="test_layer6",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


class _RecordingOracleBackend:
    """Deterministic programmable ModelBackend for Layer 6 tests."""

    def __init__(self, handler: Callable[[Any, Any], ModelOutput] | None = None) -> None:
        self._handler = handler
        self._lock = threading.Lock()
        self.contexts: list[Any] = []

    @property
    def call_count(self) -> int:
        with self._lock:
            return len(self.contexts)

    def set_handler(self, handler: Callable[[Any, Any], ModelOutput] | None) -> None:
        with self._lock:
            self._handler = handler

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        with self._lock:
            self.contexts.append(copy.deepcopy(context))
            fn = self._handler
        if fn is not None:
            return fn(context, cancellation)
        return ModelOutput(text="idle", usage={"calls": 1.0})


class TestWorldLayer6(unittest.TestCase):
    """End-to-end verification of Layer 6 (T1-T8) covering spec 6.2, 2.2, and 2.3."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="world_layer6_", ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.server: HostServer | None = None
        self._server_thread: threading.Thread | None = None
        self.host_port: int = 0
        self.base_url: str = ""
        self.admin_token: str = ""

    def tearDown(self) -> None:
        self._stop_server()
        self._tmp.cleanup()

    def _start_server(
        self,
        *,
        subdir: str = "host",
        task_policy: Any = None,
        task_pack_path: Path | str | None = None,
    ) -> HostServer:
        self._stop_server()
        data_root = self.root / subdir
        srv = HostServer(
            ("127.0.0.1", 0),
            data_root,
            task_policy=task_policy,
            task_pack_path=task_pack_path,
        )
        self.server = srv
        self.host_port = int(srv.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.host_port}"
        self.admin_token = srv.token
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        self._server_thread = th
        th.start()
        return srv

    def _stop_server(self) -> None:
        if self.server is not None:
            try:
                self.server.shutdown()
            except Exception:
                pass
            try:
                self.server.platform.close()
            except Exception:
                pass
            try:
                self.server.server_close()
            except Exception:
                pass
            self.server = None
        if self._server_thread is not None:
            self._server_thread.join(timeout=5.0)
            self._server_thread = None

    def _create_participant(self, participant_id: str, display_name: str) -> str:
        st, created, _ = _http_json(
            self.base_url,
            "POST",
            "/api/participants",
            token=self.admin_token,
            body={"participant_id": participant_id, "display_name": display_name},
        )
        self.assertEqual(st, 201, created)
        st, tok_res, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/participants/{participant_id}/tokens",
            token=self.admin_token,
            body={},
        )
        self.assertEqual(st, 201, tok_res)
        return str(tok_res["token"])

    def _install_fake_browser_fetcher(self) -> None:
        assert self.server is not None

        def _fake_fetch(url: str) -> dict[str, Any]:
            html = (
                "<html><head><title>Layer 6 Test Page</title></head>"
                f"<body><h1>Page</h1><p>Loaded {url}</p></body></html>"
            )
            return {
                "url": url,
                "final_url": url,
                "mime": "text/html",
                "charset": "utf-8",
                "body": html.encode("utf-8"),
            }

        self.server.platform.browser.set_fetcher(_fake_fetch)

    def _wait_until(self, predicate: Callable[[], bool], *, timeout: float = 5.0, interval: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(interval)
        return predicate()

    # ------------------------------------------------------------------
    # T1: Zero-code runtime hot-swap of App task policies
    # ------------------------------------------------------------------

    def test_t1_policy_hot_swap_zero_code_change(self) -> None:
        srv = self._start_server(subdir="t1")
        self.assertIsInstance(srv.platform.task_policy, NullTaskPolicy)
        self.assertEqual(srv.platform.db.meta_get("task_policy_id"), "null")

        # 1. NullTaskPolicy: participant creation injects 0 tasks.
        tok_a = self._create_participant("p_swap_a", "SwapA")
        st, res0, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(res0["items"], [])

        # 2. Hot-swap to default_onboarding_v1: injects strictly Tier 1 (2 tasks).
        pol1 = srv.platform.set_task_policy("onboarding")
        self.assertIsInstance(pol1, DeclarativePackTaskPolicy)
        self.assertEqual(srv.platform.db.meta_get("task_policy_id"), "pack:default_onboarding_v1")

        st, res1, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        tkeys1 = {t["metadata"].get("template_key") for t in res1["items"]}
        self.assertEqual(tkeys1, {"tier1.hello_talk", "tier1.first_moment"})
        self.assertTrue(all(t["metadata"].get("tier") == 1 for t in res1["items"]))

        # 3. Hot-swap to a custom external JSON task pack without restarting or modifying code.
        custom_pack_path = self.root / "custom_pack.json"
        custom_pack_path.write_text(
            json.dumps(
                {
                    "pack_id": "custom_calendar_pack",
                    "schema_version": 1,
                    "templates": [
                        {
                            "template_key": "custom.first_event",
                            "tier": 1,
                            "title": "Schedule a custom kickoff",
                            "target_ref": {"scheme": "app", "capability": "calendar"},
                            "condition": {
                                "type": "event_match",
                                "event": "calendar.event.created",
                                "actor": "$assignee",
                                "min_count": 1,
                            },
                            "reward_spec": {"kind": "note", "badge": "planner"},
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        pol2 = srv.platform.set_task_policy(f"pack:{custom_pack_path}")
        self.assertEqual(pol2.policy_id, "pack:custom_calendar_pack")
        self.assertEqual(srv.platform.db.meta_get("task_policy_id"), "pack:custom_calendar_pack")

        st, res2, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        custom_tasks = [t for t in res2["items"] if t["metadata"].get("pack_id") == "custom_calendar_pack"]
        self.assertEqual(len(custom_tasks), 1)
        self.assertEqual(custom_tasks[0]["title"], "Schedule a custom kickoff")
        custom_tid = custom_tasks[0]["task_id"]

        # Trigger calendar.event.created -> custom pack task auto-completes.
        st, cal, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=tok_a,
            body={"title": "Kickoff", "start": "2026-12-31T10:00:00Z", "end": "2026-12-31T11:00:00Z"},
        )
        self.assertEqual(st, 201, cal)
        st, custom_done, _ = _http_json(self.base_url, "GET", f"/api/tasks/{custom_tid}", token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(custom_done["task"]["status"], "completed")

        # 4. Hot-swap to BountyOnlyTaskPolicy: no onboarding injected for new participant,
        #    but manual bounty with declarative condition auto-verifies.
        pol3 = srv.platform.set_task_policy("bounty")
        self.assertIsInstance(pol3, BountyOnlyTaskPolicy)
        self.assertEqual(srv.platform.db.meta_get("task_policy_id"), "bounty")

        tok_b = self._create_participant("p_swap_b", "SwapB")
        st, res_b0, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_b)
        self.assertEqual(st, 200)
        self.assertEqual(res_b0["items"], [])

        st, bounty_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/tasks",
            token=tok_a,
            body={
                "title": "Post a release moment",
                "target_ref": {"scheme": "app", "capability": "moments"},
                "condition": {
                    "type": "event_match",
                    "event": "moments.post.created",
                    "actor": "$assignee",
                    "min_count": 1,
                },
            },
        )
        self.assertEqual(st, 201, bounty_res)
        btid = bounty_res["task"]["task_id"]

        st, claimed, _ = _http_json(self.base_url, "POST", f"/api/tasks/{btid}/claim", token=tok_b, body={})
        self.assertEqual(st, 200, claimed)
        self.assertEqual(claimed["task"]["status"], "claimed")

        st, mom, _ = _http_json(
            self.base_url,
            "POST",
            "/api/moments/publish",
            token=tok_b,
            body={"text": "Bounty completed via moment"},
        )
        self.assertEqual(st, 201, mom)

        st, bounty_after, _ = _http_json(self.base_url, "GET", f"/api/tasks/{btid}", token=tok_b)
        self.assertEqual(st, 200)
        self.assertEqual(bounty_after["task"]["status"], "completed")
        self.assertTrue(bounty_after["task"]["result"]["auto_verified"])

    # ------------------------------------------------------------------
    # T2: Multi-participant personal task isolation, anti-hijack, SSE audience
    # ------------------------------------------------------------------

    def test_t2_multi_participant_isolation_and_anti_hijack(self) -> None:
        self._start_server(subdir="t2", task_policy="onboarding")
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # Alice sees only her own 2 assignee_only tasks; Bob sees only his own 2.
        st, list_a, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(len(list_a["items"]), 2)
        self.assertTrue(all(t["assignee_id"] == "p_alice" for t in list_a["items"]))
        self.assertTrue(all(t["metadata"].get("visibility") == "assignee_only" for t in list_a["items"]))
        self.assertTrue(all(t["creator_id"] == "app:task_policy" for t in list_a["items"]))

        st, list_b, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_b)
        self.assertEqual(st, 200)
        self.assertEqual(len(list_b["items"]), 2)
        self.assertTrue(all(t["assignee_id"] == "p_bob" for t in list_b["items"]))

        alice_tid = list_a["items"][0]["task_id"]

        # Bob trying to GET Alice's assignee_only task -> 403.
        st, deny_get, _ = _http_json(self.base_url, "GET", f"/api/tasks/{alice_tid}", token=tok_b)
        self.assertEqual(st, 403, deny_get)

        # Bob trying to POST /claim Alice's pre-assigned task -> 409 Conflict.
        st, conflict_claim, _ = _http_json(self.base_url, "POST", f"/api/tasks/{alice_tid}/claim", token=tok_b, body={})
        self.assertEqual(st, 409, conflict_claim)
        self.assertEqual(conflict_claim["error"]["code"], "conflict")

        # Alice claiming then returning her assignee_only task to 'open' preserves assignee_id.
        st, a_claim, _ = _http_json(self.base_url, "POST", f"/api/tasks/{alice_tid}/claim", token=tok_a, body={})
        self.assertEqual(st, 200, a_claim)
        st, a_reopen, _ = _http_json(
            self.base_url,
            "PATCH",
            f"/api/tasks/{alice_tid}",
            token=tok_a,
            body={"status": "open"},
        )
        self.assertEqual(st, 200, a_reopen)
        self.assertEqual(a_reopen["task"]["status"], "open")
        self.assertEqual(a_reopen["task"]["assignee_id"], "p_alice")

        # SSE isolation: Bob subscribes to live SSE, then Carol joins and Alice claims her task;
        # Bob must NOT receive any assignee_only task events belonging to Alice or Carol.
        assert self.server is not None
        after_seq = self.server.platform.events.latest_seq()
        conn = http.client.HTTPConnection("127.0.0.1", self.host_port, timeout=5.0)
        self.addCleanup(conn.close)
        conn.request("GET", f"/api/events/stream?after={after_seq}", headers={"Authorization": f"Bearer {tok_b}"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)

        received_events: list[dict[str, Any]] = []
        stop_reading = threading.Event()

        def _reader() -> None:
            while not stop_reading.is_set():
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if text.startswith("data: "):
                    try:
                        ev = json.loads(text[6:])
                        received_events.append(ev)
                        if ev.get("type") == "moments.post.created":
                            break
                    except Exception:
                        pass

        reader_t = threading.Thread(target=_reader, daemon=True)
        reader_t.start()

        # Trigger Alice's private task claim + Carol's private onboarding creation + a public moment sentinel.
        _http_json(self.base_url, "POST", f"/api/tasks/{alice_tid}/claim", token=tok_a, body={})
        self._create_participant("p_carol", "Carol")
        st, sentinel, _ = _http_json(
            self.base_url,
            "POST",
            "/api/moments/publish",
            token=tok_a,
            body={"text": "sse-sentinel"},
        )
        self.assertEqual(st, 201, sentinel)

        reader_t.join(timeout=5.0)
        stop_reading.set()

        self.assertTrue(any(ev.get("type") == "moments.post.created" for ev in received_events), received_events)
        leaked = [
            ev
            for ev in received_events
            if ev.get("capability") == "tasks"
            and (ev.get("payload") or {}).get("assignee_id") in ("p_alice", "p_carol")
        ]
        self.assertEqual(leaked, [], f"Private assignee_only task events leaked to Bob's SSE: {leaked}")

    # ------------------------------------------------------------------
    # T3: Public bounty prerequisites lock + concurrent CAS claim
    # ------------------------------------------------------------------

    def test_t3_public_bounty_prerequisites_lock_and_concurrent_cas(self) -> None:
        self._start_server(subdir="t3")
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # Invalid explicit target_ref.capability returns 400.
        st, bad_ref, _ = _http_json(
            self.base_url,
            "POST",
            "/api/tasks",
            token=tok_a,
            body={"title": "Bad cap", "target_ref": {"scheme": "app", "capability": "nonexistent"}},
        )
        self.assertEqual(st, 400, bad_ref)

        # Create public bounty A and dependent bounty B (prerequisite: A).
        st, ta, _ = _http_json(self.base_url, "POST", "/api/tasks", token=tok_a, body={"title": "Step A"})
        self.assertEqual(st, 201, ta)
        tid_a = ta["task"]["task_id"]

        st, tb, _ = _http_json(
            self.base_url,
            "POST",
            "/api/tasks",
            token=tok_a,
            body={"title": "Step B", "prerequisites": {"task_ids": [tid_a], "mode": "all"}},
        )
        self.assertEqual(st, 201, tb)
        tid_b = tb["task"]["task_id"]

        # While A is open, claiming B returns 409 with unmet prerequisites.
        st, blocked, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid_b}/claim", token=tok_b, body={})
        self.assertEqual(st, 409, blocked)
        self.assertIn("unmet prerequisites", str(blocked["error"]["message"]).lower())

        # Concurrent CAS claim on A by Alice and Bob: strictly 1 gets 200, 1 gets 409.
        barrier = threading.Barrier(2, timeout=5.0)
        results: dict[str, tuple[int, Any]] = {}

        def _claim_worker(name: str, tok: str) -> None:
            barrier.wait()
            code, payload, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid_a}/claim", token=tok, body={})
            results[name] = (code, payload)

        t1 = threading.Thread(target=_claim_worker, args=("alice", tok_a))
        t2 = threading.Thread(target=_claim_worker, args=("bob", tok_b))
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        statuses = sorted(code for code, _ in results.values())
        self.assertEqual(statuses, [200, 409], results)
        winner_tok = tok_a if results["alice"][0] == 200 else tok_b

        # While A is claimed (not completed), B is still locked -> 409.
        st, still_blocked, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid_b}/claim", token=tok_b, body={})
        self.assertEqual(st, 409, still_blocked)

        # Complete A -> now B unlocks and can be claimed -> 200.
        st, done_a, _ = _http_json(
            self.base_url,
            "PATCH",
            f"/api/tasks/{tid_a}",
            token=winner_tok,
            body={"status": "completed", "result": {"ok": True}},
        )
        self.assertEqual(st, 200, done_a)

        st, claim_b, _ = _http_json(self.base_url, "POST", f"/api/tasks/{tid_b}/claim", token=tok_b, body={})
        self.assertEqual(st, 200, claim_b)
        self.assertEqual(claim_b["task"]["status"], "claimed")
        self.assertEqual(claim_b["task"]["assignee_id"], "p_bob")

    # ------------------------------------------------------------------
    # T4: Event-driven verification, progressive disclosure, out-of-order, idempotency
    # ------------------------------------------------------------------

    def test_t4_event_driven_verification_out_of_order_and_idempotency(self) -> None:
        self._start_server(subdir="t4", task_policy="onboarding")
        self._install_fake_browser_fetcher()
        tok_a = self._create_participant("p_alice", "Alice")
        tok_b = self._create_participant("p_bob", "Bob")

        # Initial state: Alice has only Tier 1 tasks (2 tasks).
        st, initial_a, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        self.assertEqual(
            {t["metadata"]["template_key"] for t in initial_a["items"]},
            {"tier1.hello_talk", "tier1.first_moment"},
        )

        # Out-of-order action BEFORE Tier 2 unlocks: Alice opens a webpage via /api/browser/open.
        st, opened, _ = _http_json(
            self.base_url,
            "POST",
            "/api/browser/open",
            token=tok_a,
            body={"url": "https://example.test/early"},
        )
        self.assertEqual(st, 201, opened)

        # Tier 2 should NOT have been issued yet, but policy state records out-of-order completion.
        assert self.server is not None
        st_oo = self.server.platform._task_policy_ctx.get_policy_state(
            "pack:default_onboarding_v1",
            "p_alice",
            "tier2.explore_browser",
        )
        self.assertIsNotNone(st_oo)
        self.assertEqual(st_oo["status"], "completed")

        # Now Alice sends a real DM via /api/talk/send -> auto-completes tier1.hello_talk
        # and unlocks Tier 2 (WITHOUT re-issuing already-completed tier2.explore_browser!).
        st, dm, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_a, body={"peer_id": "p_bob"})
        self.assertEqual(st, 200, dm)
        dm_tid = dm["thread"]["thread_id"]
        st, sent, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/send",
            token=tok_a,
            body={"thread_id": dm_tid, "text": "Hello Bob!"},
        )
        self.assertEqual(st, 201, sent)

        st, after_talk, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        by_key = {t["metadata"]["template_key"]: t for t in after_talk["items"]}
        self.assertEqual(by_key["tier1.hello_talk"]["status"], "completed")
        self.assertIn("tier2.publish_showcase", by_key)
        self.assertNotIn(
            "tier2.explore_browser",
            by_key,
            "Out-of-order completed tier2.explore_browser must NOT be re-issued",
        )

        # Replaying the exact same event_id must NOT double-count in spec_eval.
        cond_two = {"type": "event_match", "event": "talk.message.created", "actor": "$assignee", "min_count": 2}
        ev1 = {"event_id": "evt_dup_1", "type": "talk.message.created", "actor_id": "p_alice", "payload": {}}
        sat1, prog1, ch1 = evaluate_condition(cond_two, ev1, assignee_id="p_alice", progress={})
        self.assertFalse(sat1)
        self.assertTrue(ch1)
        sat_dup, prog_dup, ch_dup = evaluate_condition(cond_two, ev1, assignee_id="p_alice", progress=prog1)
        self.assertFalse(sat_dup)
        self.assertFalse(ch_dup)
        self.assertEqual(prog_dup["matched_event_ids"], ["evt_dup_1"])

        ev2 = {"event_id": "evt_dup_2", "type": "talk.message.created", "actor_id": "p_alice", "payload": {}}
        sat2, prog2, ch2 = evaluate_condition(cond_two, ev2, assignee_id="p_alice", progress=prog_dup)
        self.assertTrue(sat2)
        self.assertTrue(ch2)
        self.assertEqual(prog2["matched_event_ids"], ["evt_dup_1", "evt_dup_2"])

        # Condition depth > 3 safely rejected by validate_condition & returns False on evaluate.
        too_deep = {
            "type": "all",
            "clauses": [
                {
                    "type": "all",
                    "clauses": [
                        {
                            "type": "all",
                            "clauses": [
                                {
                                    "type": "all",
                                    "clauses": [
                                        {"type": "event_match", "event": "talk.message.created"}
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        with self.assertRaises(ValueError):
            validate_condition(too_deep)
        sat_deep, _, _ = evaluate_condition(too_deep, ev1, assignee_id="p_alice")
        self.assertFalse(sat_deep)

    # ------------------------------------------------------------------
    # T5: Cancel / delete anti-nagging persistence & world sync removal
    # ------------------------------------------------------------------

    def test_t5_cancel_delete_anti_nagging_and_world_sync_removal(self) -> None:
        self._start_server(subdir="t5", task_policy="onboarding")
        tok_a = self._create_participant("p_alice", "Alice")

        st, res_a, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        by_key = {t["metadata"]["template_key"]: t for t in res_a["items"]}
        tid_talk = by_key["tier1.hello_talk"]["task_id"]
        tid_moment = by_key["tier1.first_moment"]["task_id"]

        # Connect a real AgentWorldRuntime to verify world sync & deletion removal.
        client = AppClient(self.base_url, "p_alice", token=tok_a)
        rt = AgentWorldRuntime(
            world_id="w6_t5",
            root_dir=self.root / "w6_t5",
            participant_id="p_alice",
            app_client=client,
            initial_time=50_000.0,
        )
        rt.start(connect_app=True)
        self.addCleanup(rt.stop)

        # Pull current tasks into world via /App/任务 读.
        rec_read, exc_read = _exec_as(rt, caller_path="/Agent", target_path="/App/任务", program_name="读", args={})
        self.assertIsNone(exc_read)
        self.assertEqual(rec_read.status, "ok")
        self.assertTrue(_path_exists(rt, f"/App/任务/{tid_talk}"))
        self.assertTrue(_path_exists(rt, f"/App/任务/{tid_moment}"))

        # Alice cancels tier1.hello_talk via AppClient.tasks_update and deletes tier1.first_moment via AppClient.tasks_delete.
        upd = client.tasks_update(tid_talk, status="cancelled")
        self.assertEqual(upd["task"]["status"], "cancelled")
        deleted = client.tasks_delete(tid_moment)
        self.assertTrue(deleted["deleted"])

        # Wait for SSE delivery to remove /App/任务/<tid_moment> from world.
        removed_ok = self._wait_until(lambda: not _path_exists(rt, f"/App/任务/{tid_moment}"), timeout=5.0)
        if not removed_ok:
            client.poll_once()
        self.assertFalse(_path_exists(rt, f"/App/任务/{tid_moment}"))

        # Verify app_task_policy_state marks both templates as 'dismissed'.
        assert self.server is not None
        ctx = self.server.platform._task_policy_ctx
        self.assertEqual(
            ctx.get_policy_state("pack:default_onboarding_v1", "p_alice", "tier1.hello_talk")["status"],
            "dismissed",
        )
        self.assertEqual(
            ctx.get_policy_state("pack:default_onboarding_v1", "p_alice", "tier1.first_moment")["status"],
            "dismissed",
        )

        # Re-run on_startup, emit new event, AND restart HostServer on the same data directory:
        # neither cancelled nor deleted task may EVER be re-issued.
        self.server.platform.task_policy.on_startup(ctx)
        self.server.platform.notify_participant_ready("p_alice")
        _http_json(self.base_url, "POST", "/api/moments/publish", token=tok_a, body={"text": "after dismiss"})

        rt.stop()
        self._start_server(subdir="t5", task_policy="onboarding")

        st, after_restart, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_a)
        self.assertEqual(st, 200)
        # Only the previously cancelled task remains (status='cancelled'); zero re-issued open tasks.
        self.assertEqual(len(after_restart["items"]), 1)
        self.assertEqual(after_restart["items"][0]["task_id"], tid_talk)
        self.assertEqual(after_restart["items"][0]["status"], "cancelled")

    # ------------------------------------------------------------------
    # T6: Target-ref two-level resolution, lazy re-bind, multi-links, bad-ref safety
    # ------------------------------------------------------------------

    def test_t6_target_ref_two_level_resolution_lazy_rebind_and_bad_ref_safety(self) -> None:
        rt = AgentWorldRuntime(
            world_id="w6_t6",
            root_dir=self.root / "w6_t6",
            participant_id="p_t6",
            initial_time=60_000.0,
        )
        rt.start(connect_app=False)
        self.addCleanup(rt.stop)

        # 1. Existing target (/App/浏览器) -> exact 1-step directed edge.
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "tasks",
                "type": "tasks.task.created",
                "actor_id": "app:task_policy",
                "target": {"kind": "task", "id": "tsk_exact"},
                "payload": {
                    "task_id": "tsk_exact",
                    "title": "Visit browser",
                    "target_ref": {"scheme": "app", "capability": "browser"},
                },
            },
            raise_on_error=True,
        )
        exact_task = rt.world.get_object_by_path("/App/任务/tsk_exact")
        self.assertEqual(exact_task.data["link_binding"], "exact")
        exact_link = rt.world.get_object_by_path(f"/App/任务/tsk_exact/{TASK_LINK_CHILD_NAME}")
        self.assertEqual(exact_link.link_target, rt.world.resolve_path("/App/浏览器"))
        self.assertEqual(
            rt.world.distance(rt.world.resolve_path("/App/任务/tsk_exact"), rt.world.resolve_path("/App/浏览器")),
            1,
        )

        # 2a. Future group target -> initially fallback to /App/群聊, then auto-rebound to exact via group.updated.
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "tasks",
                "type": "tasks.task.created",
                "actor_id": "app:task_policy",
                "target": {"kind": "task", "id": "tsk_future_1"},
                "payload": {
                    "task_id": "tsk_future_1",
                    "title": "Join future group 1",
                    "target_ref": {"scheme": "app", "capability": "group", "resource_id": "g_future_1"},
                },
            },
            raise_on_error=True,
        )
        t_f1 = rt.world.get_object_by_path("/App/任务/tsk_future_1")
        self.assertEqual(t_f1.data["link_binding"], "fallback")
        link_f1 = rt.world.get_object_by_path(f"/App/任务/tsk_future_1/{TASK_LINK_CHILD_NAME}")
        self.assertEqual(link_f1.link_target, rt.world.resolve_path("/App/群聊"))

        # Emit group.updated creating /App/群聊/g_future_1 -> lazy re-bind upgrades link to exact!
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "group",
                "type": "group.updated",
                "actor_id": "p_other",
                "target": {"kind": "thread", "id": "g_future_1"},
                "payload": {"group_id": "g_future_1", "title": "Future Group 1"},
            },
            raise_on_error=True,
        )
        self.assertTrue(_path_exists(rt, "/App/群聊/g_future_1"))
        t_f1_after = rt.world.get_object_by_path("/App/任务/tsk_future_1")
        self.assertEqual(t_f1_after.data["link_binding"], "exact")
        link_f1_after = rt.world.get_object_by_path(f"/App/任务/tsk_future_1/{TASK_LINK_CHILD_NAME}")
        self.assertEqual(link_f1_after.link_target, rt.world.resolve_path("/App/群聊/g_future_1"))
        self.assertEqual(
            rt.world.distance(
                rt.world.resolve_path("/App/任务/tsk_future_1"),
                rt.world.resolve_path("/App/群聊/g_future_1"),
            ),
            1,
        )

        # 2b. Future group target rebound via talk.message.created with payload.thread_type == "group".
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "tasks",
                "type": "tasks.task.created",
                "actor_id": "app:task_policy",
                "target": {"kind": "task", "id": "tsk_future_2"},
                "payload": {
                    "task_id": "tsk_future_2",
                    "title": "Reply in future group 2",
                    "target_ref": {"scheme": "app", "capability": "group", "resource_id": "g_future_2"},
                },
            },
            raise_on_error=True,
        )
        self.assertEqual(rt.world.get_object_by_path("/App/任务/tsk_future_2").data["link_binding"], "fallback")

        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "talk",
                "type": "talk.message.created",
                "actor_id": "p_other",
                "target": {"kind": "thread", "id": "g_future_2"},
                "payload": {
                    "id": "gmsg_1",
                    "thread_id": "g_future_2",
                    "thread_type": "group",
                    "text": "hello group 2",
                },
            },
            raise_on_error=True,
        )
        self.assertEqual(rt.world.get_object_by_path("/App/任务/tsk_future_2").data["link_binding"], "exact")
        self.assertEqual(
            rt.world.get_object_by_path(f"/App/任务/tsk_future_2/{TASK_LINK_CHILD_NAME}").link_target,
            rt.world.resolve_path("/App/群聊/g_future_2"),
        )

        # 3. Multi-target metadata.target_refs creates role links.
        rt.world.dispatch_event(
            "app_external",
            {
                "capability": "tasks",
                "type": "tasks.task.created",
                "actor_id": "app:task_policy",
                "target": {"kind": "task", "id": "tsk_multi"},
                "payload": {
                    "task_id": "tsk_multi",
                    "title": "Read and publish",
                    "target_ref": {"scheme": "app", "capability": "browser"},
                    "metadata": {
                        "target_refs": {
                            "source": {"scheme": "app", "capability": "browser"},
                            "dest": {"scheme": "app", "capability": "showcase"},
                        }
                    },
                },
            },
            raise_on_error=True,
        )
        self.assertEqual(
            rt.world.get_object_by_path(f"/App/任务/tsk_multi/{TASK_LINK_CHILD_NAME}_source").link_target,
            rt.world.resolve_path("/App/浏览器"),
        )
        self.assertEqual(
            rt.world.get_object_by_path(f"/App/任务/tsk_multi/{TASK_LINK_CHILD_NAME}_dest").link_target,
            rt.world.resolve_path("/App/展示"),
        )

        # 4. Malformed / bad target_ref never crashes task sync and marks link_binding='unresolved'.
        for idx, bad_ref in enumerate(
            (
                {"scheme": "bogus", "capability": "browser"},
                {"capability": "unknown_capability"},
                {"path": "/Does/Not/Exist"},
                "not-a-dict",
            )
        ):
            tid = f"tsk_bad_{idx}"
            rt.world.dispatch_event(
                "app_external",
                {
                    "capability": "tasks",
                    "type": "tasks.task.created",
                    "actor_id": "p_other",
                    "target": {"kind": "task", "id": tid},
                    "payload": {"task_id": tid, "title": f"Bad ref {idx}", "target_ref": bad_ref},
                },
                raise_on_error=True,
            )
            bad_obj = rt.world.get_object_by_path(f"/App/任务/{tid}")
            self.assertEqual(bad_obj.data["link_binding"], "unresolved")
            self.assertFalse(_path_exists(rt, f"/App/任务/{tid}/{TASK_LINK_CHILD_NAME}"))

    # ------------------------------------------------------------------
    # T7 (CORE Spec 6.2): Zero-task independence with real B4/B5 Agent
    # ------------------------------------------------------------------

    def test_t7_zero_task_independence_with_real_b4_b5_agent(self) -> None:
        srv = self._start_server(subdir="t7", task_policy="onboarding")
        self._install_fake_browser_fetcher()

        tok_peer = self._create_participant("p_peer", "PeerHuman")
        tok_agent = self._create_participant("p_agent", "GhostAgent")

        # Verify onboarding policy issued 2 Tier-1 tasks for p_agent.
        st, agent_tasks0, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_agent)
        self.assertEqual(st, 200)
        self.assertEqual(len(agent_tasks0["items"]), 2)

        # Build a real B4/B5 AgentWorldRuntime connected via HTTP+SSE to HostServer.
        oracle_phase = {"step": "learn_habit"}

        def _oracle(ctx: Any, cancellation: Any = None) -> ModelOutput:
            if oracle_phase["step"] == "learn_habit":
                oracle_phase["step"] = "learned"
                return ModelOutput(
                    text="reply_and_grow_habit",
                    calls=(
                        ModelCall(
                            path="/App/聊天",
                            program_name="发一条消息",
                            args={"participant_id": "p_peer", "text": "hello-during-onboarding"},
                        ),
                        ModelCall(
                            path="/Agent/记忆",
                            program_name="写记录",
                            args={"key": "peer_greeting_note", "value": {"peer": "p_peer", "learned": True}},
                        ),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="包裹节点",
                            args={
                                "target": "wake_on_local_field",
                                "wrapper_name": "dm_habit_router",
                                "kind": "selector",
                            },
                        ),
                        ModelCall(
                            path="/Agent/行为树",
                            program_name="添加节点",
                            args={
                                "name": "habit_reply_peer",
                                "parent": "dm_habit_router",
                                "before": "wake_on_local_field",
                                "when": {"fact": "trigger.kind", "is": "local_field_changed"},
                                "do": {
                                    "remind": {
                                        "path": "/App/聊天",
                                        "program": "发一条消息",
                                        "args": {
                                            "participant_id": "p_peer",
                                            "text": "learned-habit-auto-reply",
                                        },
                                    }
                                },
                            },
                        ),
                    ),
                    usage={"calls": 1.0},
                )
            return ModelOutput(text="fallback_oracle", usage={"calls": 1.0})

        backend = _RecordingOracleBackend(_oracle)
        agent_client = AppClient(self.base_url, "p_agent", token=tok_agent)
        rt = AgentWorldRuntime(
            world_id="w6_t7",
            root_dir=self.root / "w6_t7",
            participant_id="p_agent",
            app_client=agent_client,
            model_backend=backend,
            initial_time=70_000.0,
            adaptation_seed=7,
        )
        rt.start(connect_app=True)
        self.addCleanup(rt.stop)

        # Pull initial onboarding tasks into /App/任务.
        _exec_as(rt, caller_path="/Agent", target_path="/App/任务", program_name="读", args={})
        tasks_obj_id = rt.world.resolve_path("/App/任务")
        self.assertEqual(len(rt.world.adjacent_objects(tasks_obj_id)), 2)

        # Phase 1: Peer sends DM #1 -> Agent wakes Oracle, replies via /App/聊天,
        # grows `habit_reply_peer` via `wrap` in /Agent/行为树, records memory & B5 dynamics.
        st, dm, _ = _http_json(self.base_url, "POST", "/api/talk/dm", token=tok_peer, body={"peer_id": "p_agent"})
        self.assertEqual(st, 200, dm)
        dm_tid = dm["thread"]["thread_id"]

        st, m1, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/send",
            token=tok_peer,
            body={"thread_id": dm_tid, "text": "Hey agent, first hello!"},
        )
        self.assertEqual(st, 201, m1)

        def _phase1_settled() -> bool:
            if rt.behavior_tree.node("habit_reply_peer") is None:
                return False
            tr, _ = _exec_as(
                rt,
                caller_path="/Agent",
                target_path="/Agent/记忆",
                program_name="读记录",
                args={"key": "execution_traces"},
            )
            return bool(tr.result and tr.result.get("found") and tr.result.get("value"))

        learned_ok = self._wait_until(_phase1_settled, timeout=6.0)
        if not learned_ok:
            agent_client.poll_once()
            learned_ok = self._wait_until(_phase1_settled, timeout=3.0)
        self.assertTrue(learned_ok, "Agent failed to grow habit_reply_peer and settle trace during Phase 1")
        self.assertEqual(backend.call_count, 1)
        self.assertEqual(rt.behavior_tree.node("wake_on_local_field")["parent"], "dm_habit_router")

        # Verify tier1.hello_talk auto-completed and Tier 2 unlocked on App.
        st, mid_tasks, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_agent)
        self.assertEqual(st, 200)
        mid_by_key = {t["metadata"]["template_key"]: t for t in mid_tasks["items"]}
        self.assertEqual(mid_by_key["tier1.hello_talk"]["status"], "completed")
        self.assertIn("tier2.explore_browser", mid_by_key)

        # Snapshot Agent's learned tree HEAD, memory, and B5 dynamics weights before stripping tasks.
        bt_head_before = rt.behavior_tree.git_status()["head"]
        mem_before, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "peer_greeting_note"},
        )
        self.assertTrue(mem_before.result["found"])
        self.assertEqual(mem_before.result["value"]["learned"], True)
        traces_before, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "execution_traces"},
        )
        self.assertGreaterEqual(len(traces_before.result["value"]), 1)
        dyn_weights_before = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 99.0, "window_seconds": 3600.0},
            oracle_configured=True,
        ).to_dict()["nodes"]

        # Phase 2: Switch to NullTaskPolicy and DELETE EVERY task on HostServer, then prune/sync world.
        srv.platform.set_task_policy("null")
        tok_by_assignee = {"p_agent": tok_agent, "p_peer": tok_peer}
        all_raw_tasks = srv.platform.tasks.list_raw(limit=500)
        for task in all_raw_tasks:
            tid = task["task_id"]
            # Each participant deletes their own assigned task (proving app:task_policy does not grant admin override).
            del_tok = tok_by_assignee.get(str(task["assignee_id"] or ""), self.admin_token)
            st, del_r, _ = _http_json(self.base_url, "DELETE", f"/api/tasks/{tid}", token=del_tok)
            self.assertEqual(st, 200, del_r)

        st, empty_res, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_agent)
        self.assertEqual(st, 200)
        self.assertEqual(empty_res["items"], [])

        # Drain SSE up through the final delete event, then prune/sync world /App/任务 and verify 0 child tasks remain.
        delete_seq = srv.platform.events.latest_seq()
        deadline_drain = time.monotonic() + 5.0
        while time.monotonic() < deadline_drain:
            if int(getattr(agent_client, "last_event_id", 0) or 0) >= delete_seq:
                break
            agent_client.poll_once()
            time.sleep(0.02)
        _exec_as(rt, caller_path="/Agent", target_path="/App/任务", program_name="读", args={"prune": True})
        self.assertEqual(rt.world.adjacent_objects(tasks_obj_id), ())

        # Verify Agent's learned BT node, Git HEAD, memory, and B5 dynamics are 100% preserved.
        self.assertEqual(rt.behavior_tree.git_status()["head"], bt_head_before)
        self.assertIsNotNone(rt.behavior_tree.node("habit_reply_peer"))
        mem_after, _ = _exec_as(
            rt,
            caller_path="/Agent",
            target_path="/Agent/记忆",
            program_name="读记录",
            args={"key": "peer_greeting_note"},
        )
        self.assertEqual(mem_after.result["value"], mem_before.result["value"])
        dyn_weights_after = rt.adaptation_strategy.dynamics.evaluate(
            now=rt.clock.now(),
            nodes=list(rt.behavior_tree.data["nodes"]),
            local_field={"location": None, "entries": {}},
            quota_snapshot={"available": True, "limit": 100.0, "remaining": 99.0, "window_seconds": 3600.0},
            oracle_configured=True,
        ).to_dict()["nodes"]
        self.assertEqual(
            dyn_weights_after["wake_on_local_field"]["slow_weight"],
            dyn_weights_before["wake_on_local_field"]["slow_weight"],
        )

        # Phase 3: With ZERO tasks in App/任务, peer sends DM #2 -> learned habit fires on its own
        # (zero extra Oracle calls!) and writes its reply back to HostServer.
        st, msgs_before_dm2, _ = _http_json(
            self.base_url,
            "GET",
            f"/api/talk/threads/{dm_tid}/messages",
            token=tok_peer,
        )
        self.assertEqual(st, 200)
        habit_replies_before = sum(
            1 for m in msgs_before_dm2["items"] if m.get("text") == "learned-habit-auto-reply"
        )
        oracle_calls_before = backend.call_count

        st, m2, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/send",
            token=tok_peer,
            body={"thread_id": dm_tid, "text": "Second message after tasks cleared!"},
        )
        self.assertEqual(st, 201, m2)

        def _habit_replied() -> bool:
            code, res, _ = _http_json(self.base_url, "GET", f"/api/talk/threads/{dm_tid}/messages", token=tok_peer)
            if code != 200:
                return False
            count = sum(1 for m in res["items"] if m.get("text") == "learned-habit-auto-reply")
            return count > habit_replies_before

        replied_ok = self._wait_until(_habit_replied, timeout=6.0)
        if not replied_ok:
            agent_client.poll_once()
            replied_ok = self._wait_until(_habit_replied, timeout=3.0)
        self.assertTrue(replied_ok, "Learned habit failed to reply via App after all tasks were removed")
        self.assertEqual(
            backend.call_count,
            oracle_calls_before,
            "Learned BT habit should handle DM #2 without needing a new Oracle wake",
        )

        # Phase 4: Verify all 7 other App capabilities operate normally with ZERO tasks.
        # (1) Talk already verified above.
        # (2) Group
        st, grp, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/create_group",
            token=tok_agent,
            body={"title": "Zero-Task Group", "members": ["p_peer"]},
        )
        self.assertEqual(st, 201, grp)
        gid = grp["thread"]["thread_id"]
        st, gmsg, _ = _http_json(
            self.base_url,
            "POST",
            "/api/talk/send",
            token=tok_agent,
            body={"thread_id": gid, "text": "group ok"},
        )
        self.assertEqual(st, 201, gmsg)

        # (3) Moments
        st, mom, _ = _http_json(
            self.base_url,
            "POST",
            "/api/moments/publish",
            token=tok_agent,
            body={"text": "moment ok with zero tasks"},
        )
        self.assertEqual(st, 201, mom)

        # (4) Calendar
        st, cal, _ = _http_json(
            self.base_url,
            "POST",
            "/api/calendar/events",
            token=tok_agent,
            body={"title": "Zero-Task Sync", "start": "2026-12-31T12:00:00Z", "end": "2026-12-31T13:00:00Z"},
        )
        self.assertEqual(st, 201, cal)

        # (5) Browser
        st, pg, _ = _http_json(
            self.base_url,
            "POST",
            "/api/browser/open",
            token=tok_agent,
            body={"url": "https://example.test/zero-tasks"},
        )
        self.assertEqual(st, 201, pg)

        # (6) Terminal
        st, term, _ = _http_json(
            self.base_url,
            "POST",
            "/api/terminal/exec",
            token=tok_agent,
            body={"command": [sys.executable, "-c", "print('zero-tasks-ok')"]},
        )
        self.assertEqual(st, 200, term)
        self.assertIn("zero-tasks-ok", term.get("stdout", ""))

        # (7) Showcase
        st, sc, _ = _http_json(
            self.base_url,
            "POST",
            "/api/showcase/items",
            token=tok_agent,
            body={"title": "Zero-Task Artifact", "content_type": "text/plain", "body": "works"},
        )
        self.assertEqual(st, 201, sc)

        # Confirm App/任务 is STILL completely empty.
        st, still_empty, _ = _http_json(self.base_url, "GET", "/api/tasks", token=tok_agent)
        self.assertEqual(st, 200)
        self.assertEqual(still_empty["items"], [])
        self.assertEqual(rt.world.adjacent_objects(tasks_obj_id), ())

    # ------------------------------------------------------------------
    # T8: Static dependency isolation, neutrality, and Layer 2/4 AST audit
    # ------------------------------------------------------------------

    def test_t8_static_dependency_isolation_and_neutrality_audit(self) -> None:
        app_services_dir = _ROOT / "src" / "harness" / "app_services"
        packages_app_dir = _ROOT / "packages" / "app"

        # 1. Zero reverse imports from src/harness/app_services/** and packages/app/** to harness_agent.
        scan_dirs = [app_services_dir]
        if packages_app_dir.is_dir():
            scan_dirs.append(packages_app_dir)

        for base_dir in scan_dirs:
            for py_file in sorted(base_dir.rglob("*.py")):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(
                                alias.name.startswith("harness_agent") or "packages.agent" in alias.name,
                                f"Reverse import {alias.name!r} in {py_file}:{node.lineno}",
                            )
                    elif isinstance(node, ast.ImportFrom):
                        mod = node.module or ""
                        self.assertFalse(
                            mod.startswith("harness_agent") or "packages.agent" in mod,
                            f"Reverse import from {mod!r} in {py_file}:{node.lineno}",
                        )

        # 2. The other 7 App capability services + partners MUST have zero imports of tasks_board / task_policies.
        other_services = (
            "talk.py",
            "moments.py",
            "calendar.py",
            "browser.py",
            "terminal.py",
            "showcase.py",
            "partners.py",
        )
        for fname in other_services:
            py_file = app_services_dir / fname
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("tasks_board", alias.name, f"{fname}:{node.lineno}")
                        self.assertNotIn("task_policies", alias.name, f"{fname}:{node.lineno}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertNotIn("tasks_board", mod, f"{fname}:{node.lineno}")
                    self.assertNotIn("task_policies", mod, f"{fname}:{node.lineno}")
                    for alias in node.names:
                        self.assertNotIn("tasks_board", alias.name, f"{fname}:{node.lineno}")
                        self.assertNotIn("task_policies", alias.name, f"{fname}:{node.lineno}")

        # 3. Participant neutrality audit on tasks_board.py and task_policies/*.py:
        #    zero hardcoded human-vs-Agent privilege literals.
        forbidden_role_literals = {"human", "is_human", "from_owner", "owner", "_owner", "bot_only"}
        task_files = [app_services_dir / "tasks_board.py", *sorted((app_services_dir / "task_policies").rglob("*.py"))]
        for py_file in task_files:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn(
                        node.value,
                        forbidden_role_literals,
                        f"Non-neutral participant literal {node.value!r} in {py_file.name}:{node.lineno}",
                    )

        # 4. app_objects.py forbidden literal & Section 0 vocabulary check + locked /App/任务 program set.
        app_objects_py = _ROOT / "packages" / "agent" / "harness_agent" / "world" / "app_objects.py"
        text = app_objects_py.read_text(encoding="utf-8")
        forbidden_terms = ("\u9999", "\u723d", "\u4fe1\u606f\u7d20", "\u7ebf", "\u8dd1", "\u7269", "\u73a9\u5177")
        for term in forbidden_terms:
            self.assertNotIn(term, text, f"Forbidden Section 0 term {term!r} found in app_objects.py")
        tree = ast.parse(text, filename=str(app_objects_py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                self.assertNotIn(node.value, {"owner", "from_owner", "_owner", "main"})

        rt = AgentWorldRuntime(
            world_id="w6_t8",
            root_dir=self.root / "w6_t8",
            participant_id="p_t8",
            initial_time=80_000.0,
        )
        rt.start(connect_app=False)
        self.addCleanup(rt.stop)
        tasks_id = rt.world.resolve_path("/App/任务")
        self.assertEqual(
            rt.world.list_programs(tasks_id),
            tuple(sorted(("sync_event", "创建任务", "读", "领取"))),
        )


if __name__ == "__main__":
    unittest.main()
