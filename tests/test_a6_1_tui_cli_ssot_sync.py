"""A6.1 integration tests: TUI & CLI full integration onto the unified App Host SSOT & participant protocol.

Verifies against a real `HostServer` (zero mocked backend):
1. Unified participant auth (`HARNESS_PARTICIPANT_TOKEN` / `HARNESS_HOST_URL`), strict 401/403 propagation
   with zero local `config.toml` or `host.json` bypass, and human/Agent protocol equivalence.
2. Bidirectional real-time sync across GUI HTTP API <-> CLI <-> TUI for all 6 core domains:
   Talk (+ Commons), Moments (no location field), Calendar (scope normalization + `/api/me` self),
   Partners, Settings (global + identity + cross-scope rejection), and Approvals (approve/deny + idempotency).
3. Zero private TUI/CLI bypass files on disk and full state persistence across HostServer restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Self
from unittest import mock

import helpers  # noqa: F401

from harness import cli
from harness.host import Host
from harness.host.app_client import (
    AppClient,
    normalize_approval_decision,
    normalize_calendar_scope,
)
from harness.host.client import RemoteError
from harness.host.server import HostServer
from harness.host.tasks import TaskHost

try:
    from harness.tui import agent as tui_agent
    from harness.tui import approvals as tui_approvals
    from harness.tui import calendar as tui_calendar
    from harness.tui import moments as tui_moments
    from harness.tui import settings as tui_settings
    from harness.tui import talk as tui_talk
    from harness.tui.chat import Chat
    from harness.tui.commands import Commands

    HAS_TUI = True
except ModuleNotFoundError:  # pure-stdlib CI runners without optional prompt_toolkit
    tui_agent = tui_approvals = tui_calendar = tui_moments = tui_settings = tui_talk = None
    Chat = Commands = None
    HAS_TUI = False


class _RunningHost:
    """Starts a real `HostServer` on an ephemeral port against a temporary data directory."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.task_host = TaskHost(self.data_dir)
        self.server = HostServer(("127.0.0.1", 0), self.task_host)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.admin_token = self.server.token
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5.0)


def _run_cli(argv: list[str], *, env_extra: dict[str, str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with mock.patch.dict(os.environ, env_extra, clear=False), \
            contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        rc = cli.main(argv)
    return int(rc or 0), stdout.getvalue(), stderr.getvalue()


class A61TuiCliSsotSyncTests(unittest.TestCase):
    def _base_env(self, tmp: Path, url: str, token: str) -> dict[str, str]:
        return {
            "HARNESS_DATA": str(tmp),
            "HARNESS_HOME": str(tmp / "home"),
            "HARNESS_HOST_URL": url,
            "HARNESS_PARTICIPANT_TOKEN": token,
        }

    def test_1_auth_strictness_no_local_bypass_and_agent_equivalence(self):
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            with _RunningHost(data_dir) as srv:
                # 1a. Explicit URL with invalid token MUST raise 401 RemoteError (never return None).
                with mock.patch.dict(
                    os.environ,
                    self._base_env(data_dir, srv.base_url, "invalid_token_xyz"),
                    clear=False,
                ):
                    with self.assertRaises(RemoteError) as ctx_false:
                        Host.connect(start=False)
                    self.assertEqual(getattr(ctx_false.exception, "status", None), 401)
                    with self.assertRaises(RemoteError) as ctx_true:
                        Host.connect(start=True)
                    self.assertEqual(getattr(ctx_true.exception, "status", None), 401)

                # 1b. Explicit URL without token MUST raise 401 (never borrow local host.json admin token).
                env_no_tok = {
                    "HARNESS_DATA": str(data_dir),
                    "HARNESS_HOME": str(data_dir / "home"),
                    "HARNESS_HOST_URL": srv.base_url,
                    "HARNESS_PARTICIPANT_TOKEN": "",
                }
                with mock.patch.dict(os.environ, env_no_tok, clear=False):
                    with self.assertRaises(RemoteError) as ctx_no_tok:
                        Host.connect(start=False)
                    self.assertEqual(getattr(ctx_no_tok.exception, "status", None), 401)

                # Create an unprivileged human participant and an agent participant.
                srv.server.auth.create_participant(
                    participant_id="alice",
                    display_name="Alice",
                    granted_by=srv.server.bootstrap_admin_id,
                )
                alice_tok = srv.server.auth.issue_token("alice", label="alice-cli")["token"]

                srv.server.auth.create_participant(
                    participant_id="bot-ops",
                    display_name="Ops Bot",
                    granted_by=srv.server.bootstrap_admin_id,
                )
                bot_tok = srv.server.auth.issue_token("bot-ops", label="bot-cli")["token"]

                # Create a pending approval so alice and bot-ops can try to decide it.
                apr = srv.server.approvals.create(
                    requester_id="alice",
                    object_kind="terminal",
                    object_id="ws-1",
                    action="exec",
                    scope_summary="run build script",
                )
                apr_id = apr["approval_id"]

                cfg_path = data_dir / "config.toml"
                before_cfg = cfg_path.read_bytes() if cfg_path.exists() else None
                admin_client = AppClient(Host(srv.base_url, srv.admin_token))
                before_partners = len(admin_client.partners_list()["partners"])

                # 1c. Unprivileged participant `alice`: partners create / config set / approvals allow MUST 403
                # with zero mutation to config.toml or partners table.
                alice_env = self._base_env(data_dir, srv.base_url, alice_tok)
                for argv in (
                    ["partners", "create", "Unauthorized Partner", "--id", "bad-partner"],
                    ["config", "set", "general.language", "en"],
                    ["approvals", "allow", apr_id],
                ):
                    rc, out, err = _run_cli(argv, env_extra=alice_env)
                    self.assertNotEqual(rc, 0, f"expected failure for {argv}, got rc=0 stdout={out!r}")
                    self.assertIn("permission_denied", (out + err).lower())

                after_cfg = cfg_path.read_bytes() if cfg_path.exists() else None
                self.assertEqual(after_cfg, before_cfg, "config.toml must NOT be touched on 403")
                self.assertEqual(len(admin_client.partners_list()["partners"]), before_partners)

                # TUI Chat._update_settings must also propagate 403 without writing local config.toml!
                if HAS_TUI:
                    chat = Chat.__new__(Chat)
                    chat.conversation = None
                    chat.host = Host(srv.base_url, alice_tok)
                    with mock.patch.dict(os.environ, alice_env, clear=False):
                        with self.assertRaises(RemoteError) as ctx_tui:
                            chat._update_settings({"general": {"language": "en"}})
                        self.assertEqual(getattr(ctx_tui.exception, "status", None), 403)
                    after_cfg2 = cfg_path.read_bytes() if cfg_path.exists() else None
                    self.assertEqual(after_cfg2, before_cfg, "TUI _update_settings must NOT bypass 403 to config.toml")

                # 1d. Grant permissions to Agent participant `bot-ops` -> exact same CLI commands succeed!
                srv.server.auth.update_permissions(
                    "bot-ops",
                    grant=["partner.create", "partner.read", "settings.global.write", "settings.global.read", "approval.decide"],
                    actor_id=srv.server.bootstrap_admin_id,
                )
                bot_env = self._base_env(data_dir, srv.base_url, bot_tok)
                rc1, out1, err1 = _run_cli(
                    ["partners", "create", "Bot Created Partner", "--id", "bot-made", "--json"],
                    env_extra=bot_env,
                )
                self.assertEqual(rc1, 0, err1)
                self.assertEqual(json.loads(out1)["partner"]["partner_id"], "bot-made")

                rc2, out2, err2 = _run_cli(
                    ["config", "set", "general.language", "zh", "--json"],
                    env_extra=bot_env,
                )
                self.assertEqual(rc2, 0, err2)
                self.assertEqual(json.loads(out2)["value"], "zh")

                rc3, out3, err3 = _run_cli(
                    ["approvals", "allow", apr_id, "--reason", "approved by bot", "--json"],
                    env_extra=bot_env,
                )
                self.assertEqual(rc3, 0, err3)
                self.assertEqual(json.loads(out3)["approval"]["status"], "approved")

    def test_2_all_six_domains_bidirectional_sync_and_restart_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            with _RunningHost(data_dir) as srv:
                admin_host = Host(srv.base_url, srv.admin_token)
                gui = AppClient(admin_host)
                admin_env = self._base_env(data_dir, srv.base_url, srv.admin_token)

                # Create a non-admin peer participant for DM / group / calendar scope testing.
                srv.server.auth.create_participant(
                    participant_id="peer-1",
                    display_name="Peer One",
                    granted_by=srv.server.bootstrap_admin_id,
                )
                peer_tok = srv.server.auth.issue_token("peer-1", label="peer-tok")["token"]
                peer_client = AppClient(Host(srv.base_url, peer_tok))

                # ── 0. Profile (/api/me) ──
                rc, out, err = _run_cli(["me", "presence", "focus", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertEqual(json.loads(out)["presence"]["status"], "focus")
                self.assertEqual(gui.me()["presence"]["status"], "focus")

                # ── 1. Partners (/api/partners*) ──
                rc, out, err = _run_cli(
                    ["partners", "create", "Nova", "--id", "nova", "--persona", "Helpful", "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)
                self.assertEqual(json.loads(out)["partner"]["partner_id"], "nova")
                self.assertTrue(any(p["partner_id"] == "nova" for p in gui.partners_list()["partners"]))

                # GUI renames partner -> CLI & TUI identities_view see updated name.
                gui.partner_update("nova", {"display_name": "Nova Prime"})
                rc, out, err = _run_cli(["partners", "show", "nova", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertEqual(json.loads(out)["partner"]["display_name"], "Nova Prime")

                if HAS_TUI:
                    seen_partner_rows: list[list[str]] = []

                    async def _capture_partners(_title, rows, **_kw):
                        seen_partner_rows.append(list(rows))

                    with mock.patch.object(tui_settings.views, "browse", side_effect=_capture_partners):
                        asyncio.run(tui_settings.identities_view(admin_host, "nova"))
                    self.assertTrue(any("Nova Prime" in r for r in seen_partner_rows[0]))

                # ── 2. Talk & Commons (/api/talk/*) ──
                dm_tid = gui.talk_dm("peer-1")["thread"]["thread_id"]
                gui.talk_send(dm_tid, "hello from gui dm")

                grp_tid = gui.talk_create_group("Squad Room", ["peer-1"])["thread"]["thread_id"]
                gui.talk_send(grp_tid, "hello from gui group")

                # CLI talk & commons read what GUI wrote.
                rc, out, err = _run_cli(["talk", "messages", dm_tid, "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(any(m["text"] == "hello from gui dm" for m in json.loads(out)["messages"]))

                rc, out, err = _run_cli(["commons", "list", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(any(t["thread_id"] == grp_tid for t in json.loads(out)["threads"]))

                # CLI talk send / react / recall & commons send -> GUI immediately sees them.
                rc, out, err = _run_cli(["talk", "send", dm_tid, "reply from cli", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                cli_mid = json.loads(out)["message"]["msg_id"]

                rc, out, err = _run_cli(["talk", "react", dm_tid, cli_mid, "👍", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(json.loads(out)["active"])

                rc, out, err = _run_cli(["commons", "send", "Squad Room", "cli commons msg", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)

                gui_dm_msgs = gui.talk_messages(dm_tid)["messages"]
                hit_cli = next(m for m in gui_dm_msgs if m["msg_id"] == cli_mid)
                self.assertEqual(hit_cli["text"], "reply from cli")
                self.assertIn("👍", hit_cli["reactions"])

                gui_grp_msgs = gui.talk_messages(grp_tid)["messages"]
                self.assertTrue(any(m["text"] == "cli commons msg" for m in gui_grp_msgs))

                # Recall via CLI -> GUI immediately sees recalled=True.
                rc, out, err = _run_cli(["talk", "recall", dm_tid, cli_mid, "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                hit_recalled = next(m for m in gui.talk_messages(dm_tid)["messages"] if m["msg_id"] == cli_mid)
                self.assertTrue(hit_recalled["recalled"])

                # TUI talk_view sees the same threads & messages.
                if HAS_TUI:
                    seen_talk: list[list[str]] = []

                    async def _capture_talk(_title, rows, **_kw):
                        seen_talk.append(list(rows))

                    with mock.patch.object(tui_talk.views, "browse", side_effect=_capture_talk):
                        asyncio.run(tui_talk.talk_view(admin_host))
                    self.assertTrue(any("Squad Room" in r for r in seen_talk[0]))

                    # TUI do_commons routes directly to /api/talk/* on real HostServer.
                    notes_commons: list[str] = []
                    cmd_stub = SimpleNamespace(
                        identity={},
                        _host=lambda: admin_host,
                        note=notes_commons.append,
                        app=SimpleNamespace(create_background_task=asyncio.run),
                        _guarded=lambda fn: fn(),
                        _view=mock.AsyncMock(),
                    )
                    Commands.do_commons(cmd_stub, f"send {grp_tid} from tui commons")
                    self.assertTrue(
                        any(m["text"] == "from tui commons" for m in gui.talk_messages(grp_tid)["messages"])
                    )

                # ── 3. Moments (/api/moments/* · strictly no location field) ──
                gui_mom = gui.moments_publish("gui moment post")["moment"]
                self.assertNotIn("location", gui_mom)

                rc, out, err = _run_cli(["moments", "feed", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(any(m["moment_id"] == gui_mom["moment_id"] for m in json.loads(out)["moments"]))

                rc, out, err = _run_cli(["moments", "publish", "cli moment post", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                cli_mom_id = json.loads(out)["moment"]["moment_id"]

                rc, out, err = _run_cli(["moments", "like", cli_mom_id, "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                rc, out, err = _run_cli(["moments", "comment", cli_mom_id, "great post", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                rc, out, err = _run_cli(
                    ["moments", "read", "--author", srv.server.bootstrap_admin_id, "--last", cli_mom_id, "--interactions", "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)

                gui_feed = gui.moments_feed()["moments"]
                synced_mom = next(m for m in gui_feed if m["moment_id"] == cli_mom_id)
                self.assertEqual(synced_mom["like_count"], 1)
                self.assertEqual(len(synced_mom["comments"]), 1)
                self.assertEqual(synced_mom["comments"][0]["text"], "great post")
                self.assertNotIn("location", synced_mom)

                # TUI moments_view reads the exact same feed.
                if HAS_TUI:
                    seen_moments: list[list[str]] = []

                    async def _capture_moments(_title, rows, **_kw):
                        seen_moments.append(list(rows))

                    with mock.patch.object(tui_moments.views, "browse", side_effect=_capture_moments):
                        asyncio.run(tui_moments.moments_view(admin_host))
                    self.assertTrue(any("cli moment post" in r for r in seen_moments[0]))

                # ── 4. Calendar (/api/calendar/events* + scope normalization + /api/me self) ──
                self.assertEqual(normalize_calendar_scope("self"), "self")
                self.assertEqual(normalize_calendar_scope("all"), "all")
                self.assertEqual(normalize_calendar_scope("peer-1"), "participant:peer-1")
                self.assertEqual(normalize_calendar_scope("participant:peer-1"), "participant:peer-1")

                peer_ev = peer_client.calendar_create("Peer Sync", "2026-12-31T10:00:00")["event"]
                gui_ev = gui.calendar_create("GUI Standup", "2026-12-31T09:00:00")["event"]

                # Bare --scope peer-1 auto-normalized to participant:peer-1 (no 400!).
                rc, out, err = _run_cli(["calendar", "list", "--scope", "peer-1", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(any(e["event_id"] == peer_ev["event_id"] for e in json.loads(out)["events"]))

                # CLI add / update / delete / restore -> GUI immediately sees them.
                rc, out, err = _run_cli(
                    ["calendar", "add", "CLI Review", "--start", "2026-12-31T14:00:00", "--repeat", "daily", "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)
                cli_ev_id = json.loads(out)["event"]["event_id"]

                rc, out, err = _run_cli(
                    ["calendar", "update", cli_ev_id, "--title", "CLI Review Updated", "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)
                rc, out, err = _run_cli(["calendar", "delete", cli_ev_id, "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertFalse(any(e["event_id"] == cli_ev_id for e in gui.calendar_events(scope="self")["events"]))

                rc, out, err = _run_cli(["calendar", "restore", cli_ev_id, "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                restored = next(e for e in gui.calendar_events(scope="self")["events"] if e["event_id"] == cli_ev_id)
                self.assertEqual(restored["title"], "CLI Review Updated")

                # TUI calendar_view uses `/api/me` participant_id (no "owner" hardcoding).
                if HAS_TUI:
                    peer_row = tui_calendar.entry_row(
                        tui_calendar._from_unified_event(peer_ev, "peer-1"),
                        viewer_id="peer-1",
                    )
                    self.assertIn("yours", peer_row)
                    other_row = tui_calendar.entry_row(
                        tui_calendar._from_unified_event(gui_ev, "peer-1"),
                        viewer_id="peer-1",
                    )
                    self.assertNotIn("yours", other_row)

                # ── 5. Settings (/api/settings/global & /api/settings/identity/{id}) ──
                rc, out, err = _run_cli(["config", "set", "general.language", "zh", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertEqual(gui.settings_global()["values"]["general"]["language"], "zh")

                rc, out, err = _run_cli(
                    ["config", "set", "--identity", "nova", "agent.daily_budget", "5", "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)
                self.assertEqual(gui.settings_identity("nova")["values"]["agent.daily_budget"], 5.0)

                # Cross-scope write rejected atomically with zero pollution.
                rc_bad, _, _ = _run_cli(
                    ["config", "set", "--identity", "nova", "general.language", "en"],
                    env_extra=admin_env,
                )
                self.assertNotEqual(rc_bad, 0)
                self.assertEqual(gui.settings_global()["values"]["general"]["language"], "zh")

                # TUI Chat.settings_values() reads the same global value.
                if HAS_TUI:
                    chat = Chat.__new__(Chat)
                    chat.conversation = None
                    chat.host = admin_host
                    self.assertEqual(chat.settings_values()["general"]["language"], "zh")

                # ── 6. Approvals (/api/approvals* + approve/deny enum + idempotency) ──
                self.assertEqual(normalize_approval_decision("allow"), "approve")
                self.assertEqual(normalize_approval_decision("approve"), "approve")
                self.assertEqual(normalize_approval_decision("deny"), "deny")

                apr1 = srv.server.approvals.create(
                    requester_id="peer-1",
                    object_kind="terminal",
                    object_id="ws-a",
                    action="exec",
                    scope_summary="deploy artifact",
                )
                apr2 = srv.server.approvals.create(
                    requester_id="peer-1",
                    object_kind="terminal",
                    object_id="ws-b",
                    action="exec",
                    scope_summary="agent confirm check",
                )

                # CLI approvals list & TUI approvals_view both see apr1.
                rc, out, err = _run_cli(["approvals", "list", "--json"], env_extra=admin_env)
                self.assertEqual(rc, 0, err)
                self.assertTrue(any(a["approval_id"] == apr1["approval_id"] for a in json.loads(out)["approvals"]))

                if HAS_TUI:
                    seen_approvals: list[list[str]] = []

                    async def _capture_approvals(_title, rows, **_kw):
                        seen_approvals.append(list(rows))

                    with mock.patch.object(tui_approvals.views, "browse", side_effect=_capture_approvals):
                        asyncio.run(tui_approvals.approvals_view(admin_host))
                    self.assertTrue(any(apr1["approval_id"][:16] in r for r in seen_approvals[0]))

                # CLI approvals allow sends normalized "approve" with Idempotency-Key.
                idem_key = "cli-apr-idem-001"
                rc, out, err = _run_cli(
                    ["approvals", "allow", apr1["approval_id"], "--idempotency-key", idem_key, "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc, 0, err)
                self.assertEqual(json.loads(out)["approval"]["status"], "approved")

                # Replaying with SAME Idempotency-Key returns cached 200 idempotently.
                rc_replay, out_replay, _ = _run_cli(
                    ["approvals", "allow", apr1["approval_id"], "--idempotency-key", idem_key, "--json"],
                    env_extra=admin_env,
                )
                self.assertEqual(rc_replay, 0)
                self.assertEqual(json.loads(out_replay)["approval"]["status"], "approved")

                # Deciding again with a NEW key fails with 410 Gone (never double-applies).
                rc_dup, _, _ = _run_cli(
                    ["approvals", "deny", apr1["approval_id"], "--idempotency-key", "cli-apr-idem-002"],
                    env_extra=admin_env,
                )
                self.assertNotEqual(rc_dup, 0)

                # AgentChat.confirm() on apr_* routes directly to /api/approvals/{id}/decide with "approve"/"deny".
                if HAS_TUI:
                    agent_chat = tui_agent.AgentChat.__new__(tui_agent.AgentChat)
                    agent_chat.host = admin_host
                    agent_chat.client = mock.Mock()
                    agent_chat.pending = {apr2["approval_id"]: {"id": apr2["approval_id"]}}
                    ans = agent_chat.confirm(accept=True, reason="confirmed in chat", request_id=apr2["approval_id"])
                    self.assertEqual(ans["approval"]["status"], "approved")
                    agent_chat.client.post.assert_not_called()
                else:
                    ans = gui.approval_decide(apr2["approval_id"], "approve", reason="confirmed in api")
                    self.assertEqual(ans["approval"]["status"], "approved")

                # Pending approvals in GUI are now completely empty!
                self.assertEqual(gui.approvals_list(status="pending")["approvals"], [])

                # ── 7. Zero Private Bypass Files on Disk ──
                self.assertFalse((data_dir / "moments" / "moments.json").exists())
                self.assertFalse((data_dir / "agents" / "nova" / "calendar.json").exists())
                self.assertTrue((data_dir / "app" / "platform.sqlite3").is_file())

            # ── 8. Restart HostServer on same data_dir -> all 6 domains read back intact ──
            with _RunningHost(data_dir) as srv2:
                gui2 = AppClient(Host(srv2.base_url, srv2.admin_token))
                self.assertTrue(any(p["partner_id"] == "nova" and p["display_name"] == "Nova Prime" for p in gui2.partners_list()["partners"]))
                self.assertTrue(any(t["thread_id"] == grp_tid for t in gui2.talk_threads()["threads"]))
                self.assertTrue(any(m["moment_id"] == cli_mom_id for m in gui2.moments_feed()["moments"]))
                self.assertTrue(any(e["event_id"] == cli_ev_id and e["title"] == "CLI Review Updated" for e in gui2.calendar_events(scope="self")["events"]))
                self.assertEqual(gui2.settings_global()["values"]["general"]["language"], "zh")
                self.assertEqual(gui2.settings_identity("nova")["values"]["agent.daily_budget"], 5.0)
                self.assertEqual(gui2.approvals_list(status="pending")["approvals"], [])
                approved_rows = gui2.approvals_list(status="approved")["approvals"]
                self.assertGreaterEqual(len(approved_rows), 2)


if __name__ == "__main__":
    unittest.main()
