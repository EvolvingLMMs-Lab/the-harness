"""C1 dual-track end-to-end integration tests (real HostServer + GUI/CLI/TUI + isolated AgentWorldRuntimes).

Verifies full end-to-end collaboration across Track A (unified App HostServer, SQLite SSOT,
GUI HTTP API, CLI, TUI) and Track B (multiple isolated AgentWorldRuntimes with real World,
SignalFieldEngine, Git-backed Behavior Tree, pluggable Dynamics, and HTTP/SSE AppClient):

- C1-T1: Bidirectional DM + multi-surface sync (GUI/CLI/TUI) + spatial field trigger + privacy isolation
- C1-T2: Multi-participant Group Chat + leave isolation
- C1-T3: Moments publish/like/comment + cross-surface sync + zero legacy `location` field
- C1-T4: Calendar cross-surface sync + scope authorization (403 negative test)
- C1-T5: Showcase publish + comment deduplication (child objects & parent `comments` list) + catalog ACL
- C1-T6: Task policy hot-swap + personal isolation + lazy target re-bind + zero-task independence
- C1-T7: Permission unlock & approval loop (202 -> CLI `--scope always` -> `approval.decided` SSE -> retry 200)
         plus human/Agent equivalence on the unified approval endpoint
- C1-T8: Full HostServer + dual AgentWorldRuntime restart persistence & SSE cursor resumption
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Self
import unittest
from unittest import mock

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

import helpers  # noqa: F401,E402

from harness import cli  # noqa: E402
from harness.app_services.task_policies import DeclarativePackTaskPolicy, NullTaskPolicy  # noqa: E402
from harness.host import Host  # noqa: E402
from harness.host.app_client import AppClient as HostAppClient  # noqa: E402
from harness.host.server import HostServer  # noqa: E402
from harness.host.tasks import TaskHost  # noqa: E402
from harness.sdk import ed25519  # noqa: E402
from harness_agent.world import (  # noqa: E402
    TASK_LINK_CHILD_NAME,
    AgentWorldRuntime,
    AppClient as WorldAppClient,
    ModelOutput,
    PathError,
    PermissionDeniedError,
)

try:
    from harness.tui import approvals as tui_approvals
    from harness.tui import calendar as tui_calendar
    from harness.tui import moments as tui_moments
    from harness.tui import talk as tui_talk

    HAS_TUI = True
except ModuleNotFoundError:  # pure-stdlib CI environments without optional prompt_toolkit
    tui_approvals = tui_calendar = tui_moments = tui_talk = None
    HAS_TUI = False


class _RunningHost:
    """Starts a real `HostServer` on an ephemeral port against an isolated temporary directory."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.task_host = TaskHost(self.data_dir)
        self.server = HostServer(("127.0.0.1", 0), self.task_host)
        self.port = int(self.server.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.admin_token = self.server.token
        self.admin_id = self.server.bootstrap_admin_id
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> Self:
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            if getattr(self.server, "platform", None) is not None:
                self.server.platform.close()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass
        self._thread.join(timeout=5.0)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


class _DeterministicBackend:
    """Deterministic ModelBackend for stable, zero-flakiness C1 infrastructure runs."""

    def invoke(self, context: Any, *, cancellation: Any = None) -> ModelOutput:
        return ModelOutput(text="c1-ok", usage={"calls": 1.0})


def _run_cli(argv: list[str], *, env_extra: dict[str, str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env_extra, clear=False), \
            contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        rc = cli.main(argv)
    return int(rc or 0), stdout.getvalue(), stderr.getvalue()


def _path_exists(rt: AgentWorldRuntime, path: str) -> bool:
    try:
        return rt.world.resolve_path(path) is not None
    except PathError:
        return False


def _wait_until(predicate: Callable[[], bool], *, timeout: float = 6.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _exec_as(
    rt: AgentWorldRuntime,
    *,
    target_path: str,
    program_name: str,
    args: dict[str, Any] | None = None,
    caller_path: str = "/Agent",
):
    caller_id = rt.world.resolve_path(caller_path)
    target_id = rt.world.resolve_path(target_path)
    assert caller_id is not None and target_id is not None, (caller_path, target_path)
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="c1_e2e",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


def _signal_event_count(rt: AgentWorldRuntime) -> int:
    return sum(
        1
        for rec in rt.world.event_records()
        if rec.get("category") == "signal"
        and isinstance(rec.get("payload"), dict)
        and rec["payload"].get("type") == "local_field_changed"
    )


class TestC1DualTrackE2E(unittest.TestCase):
    """Full dual-track integration verification covering C1-T1 through C1-T8."""

    def _base_env(self, data_dir: Path, url: str, token: str) -> dict[str, str]:
        return {
            "HARNESS_DATA": str(data_dir),
            "HARNESS_HOME": str(data_dir / "home"),
            "HARNESS_HOST_URL": url,
            "HARNESS_PARTICIPANT_TOKEN": token,
        }

    def _new_agent_runtime(
        self,
        *,
        world_id: str,
        root_dir: Path,
        participant_id: str,
        base_url: str,
        token: str | None = None,
        private_key: bytes | None = None,
        cursor_path: Path | None = None,
    ) -> AgentWorldRuntime:
        client = WorldAppClient(
            base_url,
            participant_id,
            token=token,
            private_key=private_key,
            cursor_path=cursor_path,
        )
        rt = AgentWorldRuntime(
            world_id=world_id,
            root_dir=root_dir,
            participant_id=participant_id,
            app_client=client,
            model_backend=_DeterministicBackend(),
        )
        rt.start(connect_app=True)
        return rt

    def test_c1_full_dual_track_e2e_lifecycle_and_restart(self) -> None:
        with tempfile.TemporaryDirectory(prefix="c1_dual_track_", ignore_cleanup_errors=True) as td:
            tmp = Path(td)
            app_data = tmp / "app_data"
            world_alpha_dir = tmp / "world_alpha"
            world_beta_dir = tmp / "world_beta"
            cursor_alpha = world_alpha_dir / ".world" / "app_cursor.json"
            cursor_beta = world_beta_dir / ".world" / "app_cursor.json"

            # Ed25519 keypair for agent-beta (covers challenge-response auth alongside Bearer token).
            beta_seed, beta_pub = ed25519.generate()
            beta_pub_b64 = base64.b64encode(beta_pub).decode("ascii")

            srv = _RunningHost(app_data).start()
            rt_alpha: AgentWorldRuntime | None = None
            rt_beta: AgentWorldRuntime | None = None

            try:
                human_id = srv.admin_id
                human_host = Host(srv.base_url, srv.admin_token)
                gui = HostAppClient(human_host)
                human_env = self._base_env(app_data, srv.base_url, srv.admin_token)

                # Register agent-alpha (Bearer token) and agent-beta (Ed25519 public key).
                srv.server.auth.create_participant(
                    participant_id="agent-alpha",
                    display_name="Agent Alpha",
                    granted_by=human_id,
                )
                alpha_token = srv.server.auth.issue_token("agent-alpha", label="alpha-world")["token"]

                srv.server.auth.create_participant(
                    participant_id="agent-beta",
                    display_name="Agent Beta",
                    public_key_b64=beta_pub_b64,
                    granted_by=human_id,
                )

                rt_alpha = self._new_agent_runtime(
                    world_id="world-alpha",
                    root_dir=world_alpha_dir,
                    participant_id="agent-alpha",
                    base_url=srv.base_url,
                    token=alpha_token,
                    cursor_path=cursor_alpha,
                )
                rt_beta = self._new_agent_runtime(
                    world_id="world-beta",
                    root_dir=world_beta_dir,
                    participant_id="agent-beta",
                    base_url=srv.base_url,
                    private_key=beta_seed,
                    cursor_path=cursor_beta,
                )

                # ── C1-T1: Bidirectional DM + multi-surface sync + spatial field + privacy isolation ──
                with self.subTest("C1-T1"):
                    sig_before_dm = _signal_event_count(rt_alpha)
                    dm_tid = gui.talk_dm("agent-alpha")["thread"]["thread_id"]
                    rc, out, err = _run_cli(
                        ["talk", "send", dm_tid, "hello alpha from cli", "--json"],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)

                    arrived = _wait_until(
                        lambda: _path_exists(rt_alpha, f"/App/聊天/{human_id}")
                        and rt_alpha.world.get_object_by_path(f"/App/聊天/{human_id}").data.get("message_count", 0) >= 1
                        and _signal_event_count(rt_alpha) > sig_before_dm,
                    )
                    self.assertTrue(arrived, "DM from human CLI must arrive in agent-alpha world via live SSE")
                    self.assertGreater(
                        _signal_event_count(rt_alpha),
                        sig_before_dm,
                        "Incoming DM must trigger Layer 3 local_field_changed signal",
                    )

                    rec_reply, exc = _exec_as(
                        rt_alpha,
                        target_path="/App/聊天",
                        program_name="发一条消息",
                        args={"participant_id": human_id, "text": "roger human from alpha world"},
                    )
                    self.assertIsNone(exc)
                    self.assertEqual(rec_reply.status, "ok")

                    # GUI HTTP sees reply immediately.
                    gui_dm_msgs = gui.talk_messages(dm_tid)["messages"]
                    self.assertTrue(any(m["text"] == "roger human from alpha world" for m in gui_dm_msgs))

                    # CLI sees identical messages.
                    rc, out, err = _run_cli(["talk", "messages", dm_tid, "--json"], env_extra=human_env)
                    self.assertEqual(rc, 0, err)
                    cli_texts = [m["text"] for m in json.loads(out)["messages"]]
                    self.assertIn("hello alpha from cli", cli_texts)
                    self.assertIn("roger human from alpha world", cli_texts)

                    # TUI talk_view sees the DM thread when prompt_toolkit is installed.
                    if HAS_TUI:
                        seen_talk: list[list[str]] = []

                        async def _capture_talk(_title, rows, **_kw):
                            seen_talk.append(list(rows))

                        with mock.patch.object(tui_talk.views, "browse", side_effect=_capture_talk):
                            asyncio.run(tui_talk.talk_view(human_host))
                        self.assertTrue(seen_talk and len(seen_talk[0]) >= 1)

                    # Negative check: agent-beta world has ZERO visibility into human <-> agent-alpha DM.
                    time.sleep(0.15)
                    self.assertFalse(_path_exists(rt_beta, f"/App/聊天/{human_id}"))
                    self.assertFalse(_path_exists(rt_beta, "/App/聊天/agent-alpha"))

                # ── C1-T2: Multi-participant Group Chat + leave isolation ──
                with self.subTest("C1-T2"):
                    grp = gui.talk_create_group("C1 Squad", ["agent-alpha", "agent-beta"])["thread"]
                    grp_tid = grp["thread_id"]

                    rc, out, err = _run_cli(
                        ["commons", "send", grp_tid, "human group kickoff", "--json"],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)

                    rec_a, exc_a = _exec_as(
                        rt_alpha,
                        target_path="/App/群聊",
                        program_name="发一条消息",
                        args={"group_id": grp_tid, "text": "alpha group check-in"},
                    )
                    self.assertIsNone(exc_a)
                    self.assertEqual(rec_a.status, "ok")

                    rec_b, exc_b = _exec_as(
                        rt_beta,
                        target_path="/App/群聊",
                        program_name="发一条消息",
                        args={"group_id": grp_tid, "text": "beta group check-in"},
                    )
                    self.assertIsNone(exc_b)
                    self.assertEqual(rec_b.status, "ok")

                    both_synced = _wait_until(
                        lambda: _path_exists(rt_alpha, f"/App/群聊/{grp_tid}")
                        and _path_exists(rt_beta, f"/App/群聊/{grp_tid}")
                        and rt_alpha.world.get_object_by_path(f"/App/群聊/{grp_tid}").data.get("message_count", 0) == 3
                        and rt_beta.world.get_object_by_path(f"/App/群聊/{grp_tid}").data.get("message_count", 0) == 3,
                    )
                    self.assertTrue(both_synced, "All 3 group messages must sync to both isolated worlds")
                    gui_grp_text_msgs = [
                        m for m in gui.talk_messages(grp_tid)["messages"] if m.get("kind") != "system"
                    ]
                    self.assertEqual(len(gui_grp_text_msgs), 3)

                    # agent-beta leaves the group.
                    rec_leave, exc_leave = _exec_as(
                        rt_beta,
                        target_path="/App/群聊",
                        program_name="退出",
                        args={"group_id": grp_tid},
                    )
                    self.assertIsNone(exc_leave)
                    self.assertEqual(rec_leave.status, "ok")
                    self.assertFalse(rt_beta.world.get_object_by_path(f"/App/群聊/{grp_tid}").data.get("joined"))

                    # Human and agent-alpha continue talking after agent-beta left.
                    gui.talk_send(grp_tid, "post-leave human note")
                    rec_a2, exc_a2 = _exec_as(
                        rt_alpha,
                        target_path="/App/群聊",
                        program_name="发一条消息",
                        args={"group_id": grp_tid, "text": "post-leave alpha note"},
                    )
                    self.assertIsNone(exc_a2)
                    self.assertEqual(rec_a2.status, "ok")

                    self.assertTrue(
                        _wait_until(
                            lambda: rt_alpha.world.get_object_by_path(f"/App/群聊/{grp_tid}").data.get("message_count", 0) == 5
                        )
                    )
                    time.sleep(0.2)
                    # agent-beta must NOT receive any messages sent after leaving.
                    self.assertEqual(
                        rt_beta.world.get_object_by_path(f"/App/群聊/{grp_tid}").data.get("message_count", 0),
                        3,
                    )

                # ── C1-T3: Moments + comment/like + strictly no legacy `location` field ──
                with self.subTest("C1-T3"):
                    rec_mom, exc_mom = _exec_as(
                        rt_alpha,
                        target_path="/App/朋友圈",
                        program_name="发一条",
                        args={"text": "alpha dual-track sunrise", "location": "deprecated-place"},
                    )
                    self.assertIsNone(exc_mom)
                    self.assertEqual(rec_mom.status, "ok")
                    mom_id = rec_mom.result["moment"]["id"]

                    # CLI reads feed, likes, and comments.
                    rc, out, err = _run_cli(["moments", "feed", "--json"], env_extra=human_env)
                    self.assertEqual(rc, 0, err)
                    feed_items = json.loads(out)["moments"]
                    hit_mom = next((m for m in feed_items if m["moment_id"] == mom_id), None)
                    self.assertIsNotNone(hit_mom)
                    self.assertNotIn("location", hit_mom)

                    rc, _, err = _run_cli(["moments", "like", mom_id, "--json"], env_extra=human_env)
                    self.assertEqual(rc, 0, err)
                    rc, _, err = _run_cli(
                        ["moments", "comment", mom_id, "great sunrise from human", "--json"],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)

                    # agent-beta receives moment + human comment via SSE and adds its own comment.
                    beta_saw_mom = _wait_until(
                        lambda: _path_exists(rt_beta, f"/App/朋友圈/{mom_id}")
                        and rt_beta.world.get_object_by_path(f"/App/朋友圈/{mom_id}").data.get("comment_count", 0) >= 1,
                    )
                    self.assertTrue(beta_saw_mom, "agent-beta must receive moment and human comment via SSE")

                    rec_bc, exc_bc = _exec_as(
                        rt_beta,
                        target_path="/App/朋友圈",
                        program_name="评论",
                        args={"moment_id": mom_id, "text": "beta chimes in"},
                    )
                    self.assertIsNone(exc_bc)
                    self.assertEqual(rec_bc.status, "ok")

                    # Verify both worlds + GUI + TUI agree on moment, like, and 2 comments.
                    self.assertTrue(
                        _wait_until(
                            lambda: rt_alpha.world.get_object_by_path(f"/App/朋友圈/{mom_id}").data.get("comment_count", 0) == 2
                            and rt_alpha.world.get_object_by_path(f"/App/朋友圈/{mom_id}").data.get("like_count", 0) == 1
                        )
                    )
                    gui_mom = next(m for m in gui.moments_feed()["moments"] if m["moment_id"] == mom_id)
                    self.assertEqual(gui_mom["like_count"], 1)
                    self.assertEqual(len(gui_mom["comments"]), 2)
                    self.assertNotIn("location", gui_mom)

                    if HAS_TUI:
                        seen_mom: list[list[str]] = []

                        async def _capture_mom(_title, rows, **_kw):
                            seen_mom.append(list(rows))

                        with mock.patch.object(tui_moments.views, "browse", side_effect=_capture_mom):
                            asyncio.run(tui_moments.moments_view(human_host))
                        self.assertTrue(any("alpha dual-track sunrise" in r for r in seen_mom[0]))

                # ── C1-T4: Calendar cross-surface sync + scope permission negative check ──
                with self.subTest("C1-T4"):
                    rc, out, err = _run_cli(
                        [
                            "calendar", "add", "Human Standup",
                            "--start", "2026-12-31T09:00:00Z",
                            "--end", "2026-12-31T09:30:00Z",
                            "--json",
                        ],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)
                    human_ev_id = json.loads(out)["event"]["event_id"]

                    rec_cal, exc_cal = _exec_as(
                        rt_alpha,
                        target_path="/App/日历",
                        program_name="创建日程",
                        args={
                            "title": "Alpha Deep Work",
                            "start": "2026-12-31T14:00:00Z",
                            "end": "2026-12-31T15:00:00Z",
                        },
                    )
                    self.assertIsNone(exc_cal)
                    alpha_ev_id = rec_cal.result["event"]["id"]

                    rec_cal_upd, exc_cal_upd = _exec_as(
                        rt_alpha,
                        target_path="/App/日历",
                        program_name="修改",
                        args={"event_id": alpha_ev_id, "title": "Alpha Deep Work v2"},
                    )
                    self.assertIsNone(exc_cal_upd)
                    self.assertEqual(
                        rt_alpha.world.get_object_by_path(f"/App/日历/{alpha_ev_id}").data["title"],
                        "Alpha Deep Work v2",
                    )

                    # GUI & CLI inspect self vs participant:agent-alpha scopes.
                    gui_self_evs = gui.calendar_events(scope="self")["events"]
                    self.assertTrue(any(e["event_id"] == human_ev_id for e in gui_self_evs))
                    rc, out, err = _run_cli(
                        ["calendar", "list", "--scope", "agent-alpha", "--json"],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)
                    alpha_evs = json.loads(out)["events"]
                    self.assertTrue(any(e["event_id"] == alpha_ev_id and e["title"] == "Alpha Deep Work v2" for e in alpha_evs))

                    if HAS_TUI:
                        ev_dict = next(e for e in alpha_evs if e["event_id"] == alpha_ev_id)
                        row_text = tui_calendar.entry_row(
                            tui_calendar._from_unified_event(ev_dict, "agent-alpha"),
                            viewer_id="agent-alpha",
                        )
                        self.assertIn("Alpha Deep Work v2", row_text)

                    # Negative check: agent-beta (no calendar.all.write) cannot modify human's event (403).
                    rec_deny_cal, exc_deny_cal = _exec_as(
                        rt_beta,
                        target_path="/App/日历",
                        program_name="修改",
                        args={"event_id": human_ev_id, "title": "Hijacked Title"},
                    )
                    self.assertIsInstance(exc_deny_cal, PermissionDeniedError)
                    self.assertEqual(rec_deny_cal.status, "failed")
                    still_human = next(e for e in gui.calendar_events(scope="self")["events"] if e["event_id"] == human_ev_id)
                    self.assertEqual(still_human["title"], "Human Standup")

                # ── C1-T5: Showcase publish + comment deduplication + catalog materialize ACL ──
                with self.subTest("C1-T5"):
                    rec_pub, exc_pub = _exec_as(
                        rt_alpha,
                        target_path="/App/展示",
                        program_name="发布",
                        args={"title": "C1 Architecture Sketch", "body": "# Dual Track", "tags": ["c1"]},
                    )
                    self.assertIsNone(exc_pub)
                    item_id = rec_pub.result["item"]["id"]

                    # Human comments via HTTP API.
                    human_c = human_host.post(
                        f"/api/showcase/items/{item_id}/comments",
                        {"text": "human showcase review"},
                    )["comment"]
                    human_cid = human_c["id"]

                    # agent-beta comments via /App/展示:评论.
                    rec_sc, exc_sc = _exec_as(
                        rt_beta,
                        target_path="/App/展示",
                        program_name="评论",
                        args={"item_id": item_id, "text": "beta showcase feedback"},
                    )
                    self.assertIsNone(exc_sc)
                    beta_cid = rec_sc.result["comment"]["id"]

                    # Wait for SSE sync of both comments into both worlds and verify strict deduplication.
                    synced_showcase = _wait_until(
                        lambda: _path_exists(rt_alpha, f"/App/展示/{item_id}/评论_{human_cid}")
                        and _path_exists(rt_alpha, f"/App/展示/{item_id}/评论_{beta_cid}")
                        and _path_exists(rt_beta, f"/App/展示/{item_id}/评论_{human_cid}")
                        and _path_exists(rt_beta, f"/App/展示/{item_id}/评论_{beta_cid}"),
                    )
                    self.assertTrue(synced_showcase, "Both showcase comments must sync to both worlds by exact comment_id")
                    time.sleep(0.15)  # allow any duplicate echo SSE to arrive if seam were broken

                    for label, rt in (("alpha", rt_alpha), ("beta", rt_beta)):
                        item_view = rt.world.get_object_by_path(f"/App/展示/{item_id}")
                        children = rt.world.adjacent_objects(item_view.object_id)
                        child_names = sorted(c.name for c in children)
                        self.assertEqual(
                            child_names,
                            sorted([f"评论_{human_cid}", f"评论_{beta_cid}"]),
                            f"{label} must have strictly 2 deduplicated comment children, got {child_names}",
                        )
                        parent_comments = item_view.data.get("comments", [])
                        self.assertEqual(
                            len(parent_comments),
                            2,
                            f"{label} parent comments list must be deduplicated in-place, got {parent_comments}",
                        )
                        texts = {c.get("text") for c in parent_comments}
                        self.assertEqual(texts, {"human showcase review", "beta showcase feedback"})

                    # Seed a catalog item with an entry and test install (403 without modules.manage) vs open (200).
                    human_host.post(
                        "/api/showcase/items",
                        {
                            "kind": "catalog",
                            "title": "C1 Catalog",
                            "entries": [
                                {
                                    "id": "c1-pack-demo",
                                    "title": "C1 Demo Pack",
                                    "summary": "Demo catalog entry",
                                    "body": "pack contents",
                                }
                            ],
                        },
                    )
                    rec_inst, exc_inst = _exec_as(
                        rt_alpha,
                        target_path="/App/展示",
                        program_name="安装或打开清单项",
                        args={"entry_id": "c1-pack-demo", "action": "install"},
                    )
                    self.assertIsInstance(exc_inst, PermissionDeniedError)
                    self.assertEqual(rec_inst.status, "failed")

                    rec_open, exc_open = _exec_as(
                        rt_alpha,
                        target_path="/App/展示",
                        program_name="安装或打开清单项",
                        args={"entry_id": "c1-pack-demo", "action": "open"},
                    )
                    self.assertIsNone(exc_open)
                    self.assertEqual(rec_open.status, "ok")
                    self.assertTrue(_path_exists(rt_alpha, rec_open.result["item_path"]))

                # ── C1-T6: Task policy hot-swap + lazy target re-bind + zero-task independence ──
                with self.subTest("C1-T6"):
                    pol = srv.server.platform.set_task_policy("onboarding")
                    self.assertIsInstance(pol, DeclarativePackTaskPolicy)

                    # Read tasks in both worlds -> each sees strictly its own personal Tier 1 tasks.
                    res_ta, exc_ta = _exec_as(rt_alpha, target_path="/App/任务", program_name="读", args={"prune": True})
                    self.assertIsNone(exc_ta)
                    res_tb, exc_tb = _exec_as(rt_beta, target_path="/App/任务", program_name="读", args={"prune": True})
                    self.assertIsNone(exc_tb)

                    alpha_task_ids = {t["id"] for t in res_ta.result["items"]}
                    beta_task_ids = {t["id"] for t in res_tb.result["items"]}
                    self.assertEqual(len(alpha_task_ids), 2)
                    self.assertEqual(len(beta_task_ids), 2)
                    self.assertTrue(alpha_task_ids.isdisjoint(beta_task_ids), "Personal tasks must be strictly isolated")

                    # agent-beta cannot claim agent-alpha's personal task.
                    some_alpha_tid = next(iter(alpha_task_ids))
                    rec_steal, exc_steal = _exec_as(
                        rt_beta,
                        target_path="/App/任务",
                        program_name="领取",
                        args={"task_id": some_alpha_tid},
                    )
                    self.assertIsNotNone(exc_steal)
                    self.assertEqual(rec_steal.status, "failed")

                    # Public bounty pointing to a group thread not yet materialized in agent-alpha's world.
                    deferred_grp = gui.talk_create_group("C1 Deferred Target Room", [])["thread"]
                    deferred_gid = deferred_grp["thread_id"]
                    bounty_tid = human_host.post(
                        "/api/tasks",
                        {
                            "title": "Join deferred room",
                            "target_ref": {"scheme": "app", "capability": "group", "resource_id": deferred_gid},
                        },
                    )["task"]["task_id"]

                    self.assertTrue(
                        _wait_until(
                            lambda: _path_exists(rt_alpha, f"/App/任务/{bounty_tid}")
                            and rt_alpha.world.get_object_by_path(f"/App/任务/{bounty_tid}").data.get("link_binding")
                            == "fallback"
                        )
                    )
                    bounty_view = rt_alpha.world.get_object_by_path(f"/App/任务/{bounty_tid}")
                    self.assertEqual(bounty_view.data.get("link_binding"), "fallback")
                    self.assertEqual(bounty_view.data.get("target_path"), "/App/群聊")

                    # agent-alpha sends a real DM -> auto-verifies tier1.hello_talk and unlocks Tier 2.
                    _exec_as(
                        rt_alpha,
                        target_path="/App/聊天",
                        program_name="发一条消息",
                        args={"participant_id": human_id, "text": "trigger tier1 hello_talk"},
                    )
                    unlocked_tier2 = _wait_until(
                        lambda: any(
                            t.get("metadata", {}).get("tier") == 2
                            for t in rt_alpha.app_client.tasks_list().get("items", [])
                        )
                    )
                    self.assertTrue(unlocked_tier2, "Real chat must auto-verify Tier 1 and unlock Tier 2")

                    # Now add agent-alpha to deferred_gid and post a message -> materializes /App/群聊/<deferred_gid>
                    # and automatically upgrades the bounty task's 目标链接 from fallback to exact (distance 1)!
                    human_host.post(
                        "/api/talk/thread_act",
                        {"thread_id": deferred_gid, "action": "update_members", "members": [human_id, "agent-alpha"]},
                    )
                    gui.talk_send(deferred_gid, "deferred room is live")

                    rebound = _wait_until(
                        lambda: _path_exists(rt_alpha, f"/App/群聊/{deferred_gid}")
                        and rt_alpha.world.get_object_by_path(f"/App/任务/{bounty_tid}").data.get("link_binding") == "exact",
                    )
                    self.assertTrue(rebound, "Task 目标链接 must automatically re-bind from fallback to exact")
                    link_view = rt_alpha.world.get_object_by_path(f"/App/任务/{bounty_tid}/{TASK_LINK_CHILD_NAME}")
                    target_grp_id = rt_alpha.world.resolve_path(f"/App/群聊/{deferred_gid}")
                    self.assertEqual(link_view.link_target, target_grp_id)
                    self.assertEqual(
                        rt_alpha.world.distance(
                            rt_alpha.world.resolve_path(f"/App/任务/{bounty_tid}"),
                            target_grp_id,
                        ),
                        1,
                    )

                    # Hot-swap back to NullTaskPolicy and delete all tasks -> both worlds clear /App/任务
                    # and continue operating completely independently with zero tasks.
                    pol_null = srv.server.platform.set_task_policy("null")
                    self.assertIsInstance(pol_null, NullTaskPolicy)
                    human_host.delete(f"/api/tasks/{bounty_tid}")
                    for rt in (rt_alpha, rt_beta):
                        for row in rt.app_client.tasks_list(limit=200).get("items", []):
                            tid_del = row.get("task_id") or row.get("id")
                            if tid_del:
                                rt.app_client.tasks_delete(str(tid_del))

                    for rt in (rt_alpha, rt_beta):
                        _exec_as(rt, target_path="/App/任务", program_name="读", args={"prune": True})
                        tasks_root = rt.world.resolve_path("/App/任务")
                        self.assertEqual(rt.world.adjacent_objects(tasks_root), ())

                    # Confirm zero-task independence: chat and /Agent:决策 still work cleanly.
                    tick_res = rt_alpha.tick_agent()
                    self.assertEqual(tick_res.get("record_status"), "ok")

                # ── C1-T7: Permission unlock & approval loop + human/Agent equivalence ──
                with self.subTest("C1-T7"):
                    srv.server.acl.set_rule(
                        "terminal", "ws-c1", "agent-alpha", "exec", "require_approval", updated_by=human_id
                    )
                    rec_blocked, exc_blocked = _exec_as(
                        rt_alpha,
                        target_path="/App/Terminal",
                        program_name="执行一条命令",
                        args={"command": "echo c1_approved_ok", "workspace_id": "ws-c1"},
                    )
                    self.assertEqual(rec_blocked.status, "failed")
                    self.assertEqual(rec_blocked.error["code"], "approval_required")
                    apr_id = rec_blocked.error["details"]["approval_id"]
                    self.assertTrue(apr_id)

                    # Visible in GUI HTTP, CLI, and TUI approval inbox.
                    self.assertTrue(any(a["approval_id"] == apr_id for a in gui.approvals_list(status="pending")["approvals"]))
                    rc, out, err = _run_cli(["approvals", "list", "--json"], env_extra=human_env)
                    self.assertEqual(rc, 0, err)
                    self.assertTrue(any(a["approval_id"] == apr_id for a in json.loads(out)["approvals"]))

                    if HAS_TUI:
                        seen_apr: list[list[str]] = []

                        async def _capture_apr(_title, rows, **_kw):
                            seen_apr.append(list(rows))

                        with mock.patch.object(tui_approvals.views, "browse", side_effect=_capture_apr):
                            asyncio.run(tui_approvals.approvals_view(human_host))
                        self.assertTrue(any(apr_id[:16] in r for r in seen_apr[0]))

                    # Wait for approval.requested SSE (if emitted) to settle before snapshotting signal count.
                    _wait_until(
                        lambda: (
                            rt_alpha.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}
                        ).get("approval_id") == apr_id,
                        timeout=2.0,
                    )
                    sig_before_apr = _signal_event_count(rt_alpha)
                    # Approve via CLI using `--scope always` (exact CLI flag per src/harness/cli.py).
                    rc, out, err = _run_cli(
                        ["approvals", "allow", apr_id, "--scope", "always", "--reason", "c1 grant", "--json"],
                        env_extra=human_env,
                    )
                    self.assertEqual(rc, 0, err)
                    self.assertEqual(json.loads(out)["approval"]["status"], "approved")

                    # approval.decided arrives at agent-alpha /App/Terminal and triggers spatial field change!
                    apr_arrived = _wait_until(
                        lambda: (
                            rt_alpha.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}
                        ).get("approval_id") == apr_id
                        and (
                            rt_alpha.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}
                        ).get("status") == "approved"
                        and _signal_event_count(rt_alpha) > sig_before_apr,
                    )
                    self.assertTrue(
                        apr_arrived,
                        "approval.decided must arrive at /App/Terminal via SSE and trigger local_field_changed",
                    )
                    self.assertGreater(
                        _signal_event_count(rt_alpha),
                        sig_before_apr,
                        "approval.decided mutating /App/Terminal must trigger local_field_changed",
                    )

                    # Retry command -> 200 OK and recorded in terminal_execs SQLite table.
                    rec_ok, exc_ok = _exec_as(
                        rt_alpha,
                        target_path="/App/Terminal",
                        program_name="执行一条命令",
                        args={"command": "echo c1_approved_ok", "workspace_id": "ws-c1"},
                    )
                    self.assertIsNone(exc_ok)
                    self.assertEqual(rec_ok.status, "ok")
                    self.assertIn("c1_approved_ok", str(rec_ok.result.get("stdout", "")))
                    exec_id = rec_ok.result.get("exec_id")
                    with sqlite3.connect(app_data / "app" / "platform.sqlite3") as conn:
                        row = conn.execute("SELECT exec_id, exit_code FROM terminal_execs WHERE exec_id = ?", (exec_id,)).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(int(row[1]), 0)

                    # Human/Agent equivalence: unprivileged agent-beta gets 403, then succeeds after grant.
                    srv.server.acl.set_rule(
                        "terminal", "ws-c1-eq", "agent-alpha", "exec", "require_approval", updated_by=human_id
                    )
                    rec_eq_block, _ = _exec_as(
                        rt_alpha,
                        target_path="/App/Terminal",
                        program_name="执行一条命令",
                        args={"command": "echo eq_ok", "workspace_id": "ws-c1-eq"},
                    )
                    apr_id_eq = rec_eq_block.error["details"]["approval_id"]

                    with self.assertRaises(PermissionDeniedError):
                        rt_beta.app_client.request_json(
                            "POST",
                            f"/api/approvals/{apr_id_eq}/decide",
                            body={"decision": "approve", "remember_scope": "always"},
                        )

                    srv.server.auth.update_permissions(
                        "agent-beta",
                        grant=["approval.decide", "participant.manage"],
                        actor_id=human_id,
                    )
                    dec_res = rt_beta.app_client.request_json(
                        "POST",
                        f"/api/approvals/{apr_id_eq}/decide",
                        body={"decision": "approve", "remember_scope": "always", "reason": "agent peer approved"},
                    )
                    self.assertEqual(dec_res["approval"]["status"], "approved")

                    rec_eq_ok, exc_eq_ok = _exec_as(
                        rt_alpha,
                        target_path="/App/Terminal",
                        program_name="执行一条命令",
                        args={"command": "echo eq_ok", "workspace_id": "ws-c1-eq"},
                    )
                    self.assertIsNone(exc_eq_ok)
                    self.assertIn("eq_ok", str(rec_eq_ok.result.get("stdout", "")))

                # ── C1-T8: Dual-side restart persistence + SSE cursor resumption ──
                with self.subTest("C1-T8"):
                    # Mutate agent-alpha Behavior Tree via `wrap` (native Git commit) and write /Agent/记忆.
                    tree_info = rt_alpha.behavior_tree.data.get("nodes", [])
                    target_node = next(str(n["name"]) for n in tree_info if str(n["name"]) != "root")
                    rec_wrap, exc_wrap = _exec_as(
                        rt_alpha,
                        target_path="/Agent/行为树",
                        program_name="包裹节点",
                        args={
                            "target": target_node,
                            "wrapper_name": "c1_wrapped_guard",
                            "kind": "selector",
                            "about": "C1 persistence check",
                        },
                    )
                    self.assertIsNone(exc_wrap)
                    wrapped_head_sha = rec_wrap.result["git"]["head"]
                    self.assertTrue(wrapped_head_sha)

                    rec_mem, exc_mem = _exec_as(
                        rt_alpha,
                        target_path="/Agent/记忆",
                        program_name="写记录",
                        args={"key": "c1_checkpoint", "value": {"step": "pre-restart", "verified": True}},
                    )
                    self.assertIsNone(exc_mem)

                    # Record pre-restart message counts and persisted cursor seqs.
                    pre_dm_count = rt_alpha.world.get_object_by_path(f"/App/聊天/{human_id}").data["message_count"]
                    pre_alpha_seq = rt_alpha.app_client.last_seq
                    pre_beta_seq = rt_beta.app_client.last_seq
                    self.assertGreater(pre_alpha_seq, 0)
                    self.assertGreater(pre_beta_seq, 0)
                    self.assertTrue(cursor_alpha.is_file())
                    self.assertTrue(cursor_beta.is_file())
                    self.assertEqual(json.loads(cursor_alpha.read_text(encoding="utf-8"))["last_seq"], pre_alpha_seq)
                    self.assertEqual(json.loads(cursor_beta.read_text(encoding="utf-8"))["last_seq"], pre_beta_seq)

                    # Stop both AgentWorldRuntimes and HostServer cleanly.
                    rt_alpha.stop()
                    rt_beta.stop()
                    rt_alpha = None
                    rt_beta = None
                    srv.stop()

                    # Verify zero private bypass files on disk.
                    self.assertFalse((app_data / "moments" / "moments.json").exists())
                    self.assertTrue((app_data / "app" / "platform.sqlite3").is_file())
                    self.assertTrue((app_data / "app" / "auth.sqlite3").is_file())

                    # Restart HostServer on SAME app_data (new ephemeral port) + both AgentWorldRuntimes on SAME dirs.
                    srv = _RunningHost(app_data).start()
                    human_host2 = Host(srv.base_url, srv.admin_token)
                    gui2 = HostAppClient(human_host2)

                    # Verify App state 100% persisted across restart.
                    self.assertTrue(any(m["text"] == "roger human from alpha world" for m in gui2.talk_messages(dm_tid)["messages"]))
                    gui2_grp_text_msgs = [
                        m for m in gui2.talk_messages(grp_tid)["messages"] if m.get("kind") != "system"
                    ]
                    self.assertEqual(len(gui2_grp_text_msgs), 5)
                    self.assertTrue(any(m["moment_id"] == mom_id for m in gui2.moments_feed()["moments"]))
                    self.assertTrue(any(e["event_id"] == human_ev_id for e in gui2.calendar_events(scope="self")["events"]))
                    self.assertGreaterEqual(len(gui2.approvals_list(status="approved")["approvals"]), 2)
                    self.assertEqual(gui2.approvals_list(status="pending")["approvals"], [])

                    rt_alpha = self._new_agent_runtime(
                        world_id="world-alpha",
                        root_dir=world_alpha_dir,
                        participant_id="agent-alpha",
                        base_url=srv.base_url,
                        token=alpha_token,
                        cursor_path=cursor_alpha,
                    )
                    rt_beta = self._new_agent_runtime(
                        world_id="world-beta",
                        root_dir=world_beta_dir,
                        participant_id="agent-beta",
                        base_url=srv.base_url,
                        private_key=beta_seed,
                        cursor_path=cursor_beta,
                    )

                    # Cursors resumed immediately from disk without replaying historical seqs.
                    self.assertGreaterEqual(rt_alpha.app_client.last_seq, pre_alpha_seq)
                    self.assertGreaterEqual(rt_beta.app_client.last_seq, pre_beta_seq)

                    # World objects, Git BT commit, /Agent/记忆, and dynamics file all persisted.
                    self.assertEqual(rt_alpha.behavior_tree.git_status()["head"], wrapped_head_sha)
                    self.assertIn(
                        "c1_wrapped_guard",
                        [str(n["name"]) for n in rt_alpha.behavior_tree.data.get("nodes", ())],
                    )
                    rec_mem_read, exc_mem_read = _exec_as(
                        rt_alpha,
                        target_path="/Agent/记忆",
                        program_name="读记录",
                        args={"key": "c1_checkpoint"},
                    )
                    self.assertIsNone(exc_mem_read)
                    self.assertTrue(rec_mem_read.result["found"])
                    self.assertEqual(rec_mem_read.result["value"], {"step": "pre-restart", "verified": True})
                    self.assertTrue((world_alpha_dir / ".world" / "agent_tree" / "tree-dynamics.json").is_file())

                    # Send 1 brand-new DM after restart -> arrives with strictly +1 count (zero replay duplication).
                    time.sleep(0.2)
                    self.assertEqual(
                        rt_alpha.world.get_object_by_path(f"/App/聊天/{human_id}").data["message_count"],
                        pre_dm_count,
                        "Reconnecting with persisted cursor must not duplicate historical DM messages",
                    )
                    gui2.talk_send(dm_tid, "post-restart fresh dm")
                    got_fresh = _wait_until(
                        lambda: rt_alpha.world.get_object_by_path(f"/App/聊天/{human_id}").data["message_count"]
                        == pre_dm_count + 1,
                    )
                    self.assertTrue(got_fresh, "Post-restart DM must arrive via resumed SSE stream")
                    self.assertGreater(rt_alpha.app_client.last_seq, pre_alpha_seq)
                    self.assertEqual(
                        json.loads(cursor_alpha.read_text(encoding="utf-8"))["last_seq"],
                        rt_alpha.app_client.last_seq,
                    )
            finally:
                for rt in (rt_alpha, rt_beta):
                    if rt is not None:
                        try:
                            rt.stop()
                        except Exception:
                            pass
                srv.stop()

    def test_c1_seam_fixes_unit_contracts(self) -> None:
        """Focused contract checks for AppClient cursor recovery and legacy location stripping."""
        with tempfile.TemporaryDirectory(prefix="c1_seams_", ignore_cleanup_errors=True) as td:
            tmp = Path(td)

            # 1. Corrupt cursor file falls back cleanly to initial_last_seq.
            bad_cursor = tmp / "bad_cursor.json"
            bad_cursor.write_text("{not valid json", encoding="utf-8")
            c1 = WorldAppClient(
                "http://127.0.0.1:1",
                "agent-x",
                token="tok",
                cursor_path=bad_cursor,
                initial_last_seq=7,
            )
            self.assertEqual(c1.last_seq, 7)

            # 2. Mismatched participant_id cursor file is ignored cleanly.
            other_cursor = tmp / "other_cursor.json"
            other_cursor.write_text(json.dumps({"participant_id": "agent-y", "last_seq": 99}), encoding="utf-8")
            c2 = WorldAppClient(
                "http://127.0.0.1:1",
                "agent-x",
                token="tok",
                cursor_path=other_cursor,
                initial_last_seq=3,
            )
            self.assertEqual(c2.last_seq, 3)

            # 3. Matching participant_id cursor file restores last_seq.
            good_cursor = tmp / "good_cursor.json"
            good_cursor.write_text(json.dumps({"participant_id": "agent-x", "last_seq": 42}), encoding="utf-8")
            c3 = WorldAppClient(
                "http://127.0.0.1:1",
                "agent-x",
                token="tok",
                cursor_path=good_cursor,
            )
            self.assertEqual(c3.last_seq, 42)

            # 4. publish_moment accepts optional location argument for compat but never sends it in JSON body.
            captured_bodies: list[dict[str, Any]] = []

            def _fake_request(method: str, path: str, *, query=None, body=None, idempotency_key=None):
                captured_bodies.append(dict(body or {}))
                return {"ok": True, "moment": {"id": "mom_1", "text": (body or {}).get("text", "")}}

            with mock.patch.object(c3, "request_json", side_effect=_fake_request):
                c3.publish_moment("no location here", location="should-be-dropped")
            self.assertEqual(len(captured_bodies), 1)
            self.assertEqual(captured_bodies[0], {"text": "no location here"})
            self.assertNotIn("location", captured_bodies[0])


if __name__ == "__main__":
    unittest.main()
