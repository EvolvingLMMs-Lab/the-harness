"""A1.1 contract and integration tests: unified participant identity, capability permissions,
object-level ACLs, approval gates, spoof prevention, and restart persistence.

Runs against real local `ThreadingHTTPServer` (`TaskServer` / `HostServer`) instances bound
to ephemeral ports with isolated temporary data directories.
"""

from __future__ import annotations

import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.core import atomic_write, ed25519  # noqa: E402
from harness.host import Host, address_file  # noqa: E402
from harness.host.acl import AclStore, ApprovalStore  # noqa: E402
from harness.host.auth import (  # noqa: E402
    ADMIN_UNLOCK_PERMISSIONS,
    AuthStore,
    DEFAULT_PARTICIPANT_PERMISSIONS,
    PERMISSIONS,
)
from harness.host.server import HostServer  # noqa: E402
from harness.host.tasks import TaskHost, TaskServer  # noqa: E402
from harness_agent.memory import state as agent_state  # noqa: E402
from harness_agent.places.calendar import Calendar  # noqa: E402
from harness_agent.places.commons import CommonsSpace  # noqa: E402
from harness_agent.places.moments import MomentsStore  # noqa: E402


def _http_json(
    base_url: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    use_bearer: bool = True,
    body: dict | None = None,
    headers: dict | None = None,
) -> tuple[int, dict, dict]:
    """Perform a real HTTP request and return (status, parsed_json, lowercased_headers)."""
    hdrs = dict(headers or {})
    if token:
        if use_bearer:
            hdrs["Authorization"] = f"Bearer {token}"
        else:
            hdrs["X-Session-API-Key"] = token
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = Request(base_url + path, data=data, headers=hdrs, method=method)
    try:
        with urlopen(req, timeout=15.0) as resp:
            raw = resp.read()
            parsed = json.loads(raw) if raw else {}
            return resp.status, parsed, {k.lower(): v for k, v in resp.headers.items()}
    except HTTPError as err:
        raw = err.read()
        err.close()
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"raw": raw.decode("utf-8", "replace")}
        return err.code, parsed, {k.lower(): v for k, v in err.headers.items()}


def _http_raw(base_url: str, path: str, headers: dict | None = None) -> tuple[int, bytes, dict]:
    req = Request(base_url + path, headers=dict(headers or {}), method="GET")
    try:
        with urlopen(req, timeout=15.0) as resp:
            return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
    except HTTPError as err:
        raw = err.read()
        err.close()
        return err.code, raw, {k.lower(): v for k, v in err.headers.items()}


class A11ParticipantAuthAndAclTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.home_dir = self.root / "home"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.data_dir),
                "HARNESS_HOME": str(self.home_dir),
            },
        )
        self._env.start()

        self.task_host = TaskHost(self.data_dir)
        self.server = HostServer(("127.0.0.1", 0), self.task_host)
        self.commons = CommonsSpace(self.data_dir / "commons")
        self.moments_store = MomentsStore(self.data_dir / "moments")
        self.server._w2a_moments_store = self.moments_store

        # Lightweight agent background service exposing commons + calendar for live HTTP tests.
        self._calendars: dict[str, Calendar] = {}
        self._lives: dict[str, SimpleNamespace] = {}

        def _get_life(ident_id: str):
            if ident_id not in self._lives:
                ident = agent_state.Identity(ident_id, create=True)
                chats_stub = SimpleNamespace(record=lambda *a, **k: None)
                life_stub = SimpleNamespace(
                    identity=ident,
                    clock=time.time,
                    chats=chats_stub,
                    sessions={},
                    alive=True,
                    paused=False,
                    paused_own=False,
                    close=lambda: None,
                    commons_policy=lambda: "do",
                    pause_own=lambda *a, **k: None,
                    trigger_initial_orientation=lambda: None,
                )
                life_stub.calendar = Calendar(life_stub)
                self._lives[ident_id] = life_stub
            return self._lives[ident_id]

        self.server.background["agent"] = SimpleNamespace(
            get_commons=lambda: self.commons,
            life=_get_life,
            lives=self._lives,
            active=lambda: list(self._lives.values()),
            close=lambda: None,
            keep_alive=lambda: False,
        )

        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self.server.server_address[:2]
        self.base_url = f"http://{host}:{port}"
        self.admin_token = self.server.token

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)
        self.task_host.close()
        self._env.stop()
        self._tmp.cleanup()

    def _create_participant_with_token(
        self,
        participant_id: str,
        display_name: str,
        *,
        public_key_b64: str | None = None,
        permissions: list[str] | None = None,
    ) -> tuple[dict, str, str]:
        body: dict = {"participant_id": participant_id, "display_name": display_name}
        if public_key_b64 is not None:
            body["public_key_b64"] = public_key_b64
        if permissions is not None:
            body["permissions"] = permissions
        st, created, _ = _http_json(
            self.base_url, "POST", "/api/participants", token=self.admin_token, body=body
        )
        self.assertEqual(st, 201, created)
        st, tok, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/participants/{participant_id}/tokens",
            token=self.admin_token,
            body={"label": f"{participant_id}-tok"},
        )
        self.assertEqual(st, 201, tok)
        return created, tok["token"], tok["token_id"]

    # ── T1: Missing / forged / revoked credentials rejected with 401 ──

    def test_t1_missing_forged_and_revoked_tokens_rejected(self):
        for path in ("/api/me", "/api/info", "/api/agent/identities"):
            st, data, _ = _http_json(self.base_url, "GET", path, token=None)
            self.assertEqual(st, 401, (path, data))
            self.assertFalse(data["ok"])
            self.assertEqual(data["error"]["code"], "unauthorized")

            st, data, _ = _http_json(self.base_url, "GET", path, token="forged-bogus-token")
            self.assertEqual(st, 401, (path, data))
            self.assertEqual(data["error"]["code"], "unauthorized")

        # Create a participant token, confirm it works, then revoke it and verify immediate 401.
        _, bot_tok, bot_tid = self._create_participant_with_token("agent_t1", "Agent T1")
        st, me_data, _ = _http_json(self.base_url, "GET", "/api/me", token=bot_tok)
        self.assertEqual(st, 200)
        self.assertEqual(me_data["participant_id"], "agent_t1")

        st, rev, _ = _http_json(
            self.base_url,
            "DELETE",
            f"/api/participants/agent_t1/tokens/{bot_tid}",
            token=self.admin_token,
        )
        self.assertEqual(st, 200, rev)
        self.assertTrue(rev["ok"])

        st, after_rev, _ = _http_json(self.base_url, "GET", "/api/me", token=bot_tok)
        self.assertEqual(st, 401, after_rev)
        self.assertEqual(after_rev["error"]["code"], "unauthorized")

        # Even revoking the bootstrap token itself invalidates it (no hardcoded self.server.token bypass).
        st, backup_tok, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/participants/{self.server.bootstrap_admin_id}/tokens",
            token=self.admin_token,
            body={"label": "backup-admin"},
        )
        self.assertEqual(st, 201)
        st, _ = _http_json(
            self.base_url,
            "DELETE",
            f"/api/participants/{self.server.bootstrap_admin_id}/tokens/{self.server._bootstrap_token_id}",
            token=backup_tok["token"],
        )[:2]
        self.assertEqual(st, 200)
        st, after_boot_rev, _ = _http_json(self.base_url, "GET", "/api/me", token=self.admin_token)
        self.assertEqual(st, 401, after_boot_rev)
        # Swap admin_token for tearDown / sanity
        self.admin_token = backup_tok["token"]

    # ── T2: GET /api/me & PATCH /api/me identity isolation ──

    def test_t2_me_profile_and_presence_isolation(self):
        _, bot_tok, _ = self._create_participant_with_token("agent_b", "Agent B")

        st_a, me_a, _ = _http_json(self.base_url, "GET", "/api/me", token=self.admin_token)
        st_b, me_b, _ = _http_json(self.base_url, "GET", "/api/me", token=bot_tok)
        self.assertEqual(st_a, 200)
        self.assertEqual(st_b, 200)
        self.assertEqual(me_a["participant_id"], self.server.bootstrap_admin_id)
        self.assertEqual(set(me_a["permissions"]), set(PERMISSIONS))
        self.assertEqual(me_b["participant_id"], "agent_b")
        self.assertEqual(
            set(me_b["permissions"]),
            set(DEFAULT_PARTICIPANT_PERMISSIONS | {"settings.global.read"}),
        )

        # Agent B updates own display_name and presence -> resting (silent delivery)
        st, upd, _ = _http_json(
            self.base_url,
            "PATCH",
            "/api/me",
            token=bot_tok,
            body={"display_name": "Agent B Renamed", "presence": {"status": "resting"}},
        )
        self.assertEqual(st, 200, upd)
        self.assertEqual(upd["display_name"], "Agent B Renamed")
        self.assertEqual(upd["presence"]["status"], "resting")
        self.assertEqual(upd["presence"]["delivery_mode"], "silent")

        # Admin A is completely unaffected
        st_a2, me_a2, _ = _http_json(self.base_url, "GET", "/api/me", token=self.admin_token)
        self.assertEqual(st_a2, 200)
        self.assertEqual(me_a2["display_name"], me_a["display_name"])
        self.assertEqual(me_a2["presence"]["status"], "online")

    # ── T3: Ed25519 challenge-response exchange & replay protection ──

    def test_t3_ed25519_challenge_exchange_and_replay_guard(self):
        seed, pub = ed25519.generate()
        pub_b64 = base64.b64encode(pub).decode("ascii")
        st, created, _ = _http_json(
            self.base_url,
            "POST",
            "/api/participants",
            token=self.admin_token,
            body={"participant_id": "agent_c", "display_name": "Agent C", "public_key_b64": pub_b64},
        )
        self.assertEqual(st, 201, created)

        # Public challenge request (no bearer token needed)
        st, chg, _ = _http_json(
            self.base_url,
            "POST",
            "/api/auth/challenge",
            body={"participant_id": "agent_c"},
        )
        self.assertEqual(st, 200, chg)
        nonce = base64.b64decode(chg["nonce_b64"])

        # Tampered signature -> 401
        bad_sig = base64.b64encode(ed25519.sign(seed, nonce + b"tampered")).decode("ascii")
        st, bad_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/auth/token",
            body={
                "challenge_id": chg["challenge_id"],
                "participant_id": "agent_c",
                "signature_b64": bad_sig,
            },
        )
        self.assertEqual(st, 401, bad_res)
        self.assertEqual(bad_res["error"]["code"], "unauthorized")

        # Valid signature -> session token works on /api/me
        good_sig = base64.b64encode(ed25519.sign(seed, nonce)).decode("ascii")
        st, tok_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/auth/token",
            body={
                "challenge_id": chg["challenge_id"],
                "participant_id": "agent_c",
                "signature_b64": good_sig,
            },
        )
        self.assertEqual(st, 200, tok_res)
        self.assertEqual(tok_res["participant_id"], "agent_c")

        st, me_c, _ = _http_json(self.base_url, "GET", "/api/me", token=tok_res["token"])
        self.assertEqual(st, 200, me_c)
        self.assertEqual(me_c["participant_id"], "agent_c")

        # Replay of consumed challenge -> 409 Conflict
        st, replay_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/auth/token",
            body={
                "challenge_id": chg["challenge_id"],
                "participant_id": "agent_c",
                "signature_b64": good_sig,
            },
        )
        self.assertEqual(st, 409, replay_res)
        self.assertEqual(replay_res["error"]["code"], "conflict")

    # ── T4: Spoof guard (forged actor_id/viewer/sender_id/from_owner/by/authority ignored) ──

    def test_t4_spoofed_identity_fields_are_stripped(self):
        _, bot_tok, _ = self._create_participant_with_token("agent_b", "Agent B")

        # 1. Moments publish with forged actor_id="owner"
        st, mom_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/moments",
            token=bot_tok,
            body={
                "op": "publish",
                "text": "hello from spoof attempt",
                "actor_id": "owner",
                "viewer": "owner",
                "sender_id": "owner",
                "from_owner": True,
                "by": "owner",
                "authority": "owner",
            },
        )
        self.assertEqual(st, 200, mom_res)
        self.assertEqual(mom_res["moment"]["author_id"], "agent_b")

        # 2. Commons send with forged actor_id="owner", from_owner=True
        st, cm_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/commons",
            token=bot_tok,
            body={
                "action": "send",
                "room": "lounge",
                "text": "spoofed commons msg",
                "actor_id": "owner",
                "sender_id": "owner",
                "from_owner": True,
            },
        )
        self.assertEqual(st, 200, cm_res)
        self.assertEqual(cm_res["message"]["sender"], "agent_b")
        self.assertFalse(cm_res["message"]["from_owner"])

        # 3. Calendar add on agent_b's own calendar with forged by="owner"
        agent_state.create("agent_b", display="Agent B")
        st, cal_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/calendar",
            token=bot_tok,
            body={
                "identity": "agent_b",
                "action": "add",
                "title": "Standup",
                "at": time.time() + 3600,
                "by": "owner",
                "actor_id": "owner",
            },
        )
        self.assertEqual(st, 200, cal_res)
        self.assertEqual(cal_res["result"]["by"], "agent_b")

    # ── T5: Symmetric permission unlock (agent granted perms == human; admin revoked == denied) ──

    def test_t5_permission_unlock_symmetry_and_owner_revocation(self):
        _, bot_tok, _ = self._create_participant_with_token("agent_b", "Agent B")

        # (a) Without management permissions, Agent B is denied with 403 + permission field
        denied_cases = [
            ("POST", "/api/agent/identity", {"action": "new", "id": "bot_x", "name": "Bot X"}, "partner.create"),
            ("POST", "/api/agent/identity", {"action": "rename", "id": "default", "name": "X"}, "partner.update"),
            ("POST", "/api/agent/identity", {"action": "delete", "id": "default"}, "partner.delete"),
            ("POST", "/api/app/settings", {"agent": {"proactive": "off"}}, "settings.global.write"),
            ("POST", "/api/app/packages/enable", {"name": "nonexistent", "on": True}, "modules.manage"),
            ("PATCH", "/api/participants/agent_b/permissions", {"grant": ["partner.create"]}, "participant.manage"),
            ("POST", "/api/host/recover", {}, "host.control"),
        ]
        for method, path, body, expected_perm in denied_cases:
            st, res, _ = _http_json(self.base_url, method, path, token=bot_tok, body=body)
            self.assertEqual(st, 403, (method, path, res))
            self.assertEqual(res["error"]["code"], "permission_denied")
            self.assertEqual(res["error"]["permission"], expected_perm)

        # (b) Grant management permissions to Agent B -> exact same HTTP routes succeed!
        st, granted, _ = _http_json(
            self.base_url,
            "PATCH",
            "/api/participants/agent_b/permissions",
            token=self.admin_token,
            body={
                "grant": [
                    "partner.read",
                    "partner.create",
                    "partner.update",
                    "partner.delete",
                    "settings.global.write",
                    "modules.manage",
                ]
            },
        )
        self.assertEqual(st, 200, granted)
        self.assertIn("partner.create", granted["permissions"])

        # Agent B creates, renames, reads, and deletes a partner using the identical endpoints
        st, res_new, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/identity",
            token=bot_tok,
            body={"action": "new", "id": "bot_x", "name": "Bot X"},
        )
        self.assertEqual(st, 200, res_new)
        self.assertTrue(any(row["id"] == "bot_x" for row in res_new))

        st, res_ren, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/identity",
            token=bot_tok,
            body={"action": "rename", "id": "bot_x", "name": "Bot X2"},
        )
        self.assertEqual(st, 200, res_ren)
        self.assertTrue(any(row["id"] == "bot_x" and row["name"] == "Bot X2" for row in res_ren))

        st, res_list, _ = _http_json(self.base_url, "GET", "/api/agent/identities", token=bot_tok)
        self.assertEqual(st, 200, res_list)

        st, res_del, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/identity",
            token=bot_tok,
            body={"action": "delete", "id": "bot_x"},
        )
        self.assertEqual(st, 200, res_del)
        self.assertFalse(any(row["id"] == "bot_x" for row in res_del))

        # Agent B updates global settings via POST /api/app/settings
        st, res_set, _ = _http_json(
            self.base_url,
            "POST",
            "/api/app/settings",
            token=bot_tok,
            body={"agent": {"proactive": "off"}},
        )
        self.assertEqual(st, 200, res_set)

        # Agent B passes modules.manage gate on /api/app/packages/enable (hits domain 400 for unknown pkg, not 403)
        st, res_pkg, _ = _http_json(
            self.base_url,
            "POST",
            "/api/app/packages/enable",
            token=bot_tok,
            body={"name": "nonexistent_pkg_xyz", "on": True},
        )
        self.assertNotEqual(st, 403, res_pkg)

        # (c) Revoke partner.create from the bootstrap "owner" account itself -> "owner" gets 403!
        admin_id = self.server.bootstrap_admin_id
        st, rev_own, _ = _http_json(
            self.base_url,
            "PATCH",
            f"/api/participants/{admin_id}/permissions",
            token=self.admin_token,
            body={"revoke": ["partner.create"]},
        )
        self.assertEqual(st, 200, rev_own)
        self.assertNotIn("partner.create", rev_own["permissions"])

        st, denied_owner, _ = _http_json(
            self.base_url,
            "POST",
            "/api/agent/identity",
            token=self.admin_token,
            body={"action": "new", "id": "bot_y", "name": "Bot Y"},
        )
        self.assertEqual(st, 403, denied_owner)
        self.assertEqual(denied_owner["error"]["code"], "permission_denied")
        self.assertEqual(denied_owner["error"]["permission"], "partner.create")

    # ── T6: Dynamic object-level ACL (deny -> require_approval -> allow) ──

    def test_t6_object_acl_dynamic_transitions(self):
        _, bot_tok, _ = self._create_participant_with_token("agent_b", "Agent B")

        # 1. Configure deny on ("terminal", "term_1") for agent_b
        st, r1, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "terminal",
                "object_id": "term_1",
                "subject_id": "agent_b",
                "action": "exec",
                "effect": "deny",
            },
        )
        self.assertEqual(st, 200, r1)
        st, chk1, _ = _http_json(
            self.base_url,
            "POST",
            "/api/acl/check",
            token=bot_tok,
            body={"object_kind": "terminal", "object_id": "term_1", "action": "exec"},
        )
        self.assertEqual(st, 403, chk1)
        self.assertEqual(chk1["error"]["code"], "permission_denied")
        self.assertEqual(chk1["error"]["target"], "terminal:term_1")

        # 2. Switch dynamically to require_approval -> 202 Accepted + apr_<hex>
        st, r2, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "terminal",
                "object_id": "term_1",
                "subject_id": "agent_b",
                "action": "exec",
                "effect": "require_approval",
            },
        )
        self.assertEqual(st, 200, r2)
        st, chk2, _ = _http_json(
            self.base_url,
            "POST",
            "/api/acl/check",
            token=bot_tok,
            body={
                "object_kind": "terminal",
                "object_id": "term_1",
                "action": "exec",
                "scope_summary": "run pytest in workspace",
            },
        )
        self.assertEqual(st, 202, chk2)
        self.assertFalse(chk2["ok"])
        self.assertEqual(chk2["error"]["code"], "approval_required")
        self.assertTrue(str(chk2["error"]["approval_id"]).startswith("apr_"))

        # 3. Switch dynamically to allow -> 200 OK
        st, r3, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "terminal",
                "object_id": "term_1",
                "subject_id": "agent_b",
                "action": "exec",
                "effect": "allow",
            },
        )
        self.assertEqual(st, 200, r3)
        st, chk3, _ = _http_json(
            self.base_url,
            "POST",
            "/api/acl/check",
            token=bot_tok,
            body={"object_kind": "terminal", "object_id": "term_1", "action": "exec"},
        )
        self.assertEqual(st, 200, chk3)
        self.assertTrue(chk3["ok"])
        self.assertEqual(chk3["effect"], "allow")

    # ── T7: Approval gate, agent approver, first-answer-wins & expiry (410 Gone) ──

    def test_t7_approval_gate_first_answer_wins_and_expiry(self):
        _, bot_b_tok, _ = self._create_participant_with_token("agent_b", "Agent B")
        _, bot_c_tok, _ = self._create_participant_with_token("agent_c", "Agent C")
        _, bot_d_tok, _ = self._create_participant_with_token("agent_d", "Agent D")

        # Require approval on ("terminal", "term_2")
        st, _ = _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "terminal",
                "object_id": "term_2",
                "subject_id": "agent_b",
                "action": "exec",
                "effect": "require_approval",
            },
        )[:2]
        self.assertEqual(st, 200)

        st, req_res, _ = _http_json(
            self.base_url,
            "POST",
            "/api/acl/check",
            token=bot_b_tok,
            body={"object_kind": "terminal", "object_id": "term_2", "action": "exec"},
        )
        self.assertEqual(st, 202, req_res)
        apr_id = req_res["error"]["approval_id"]

        # (a) Unprivileged Agent C cannot see or decide the approval
        st, list_c, _ = _http_json(self.base_url, "GET", "/api/approvals", token=bot_c_tok)
        self.assertEqual(st, 200)
        self.assertFalse(any(a["approval_id"] == apr_id for a in list_c["approvals"]))

        st, dec_c, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr_id}/decide",
            token=bot_c_tok,
            body={"decision": "approve"},
        )
        self.assertEqual(st, 403, dec_c)
        self.assertEqual(dec_c["error"]["code"], "permission_denied")

        # (b) Grant approval.decide to Agent D -> Agent D sees & approves it
        st, _ = _http_json(
            self.base_url,
            "PATCH",
            "/api/participants/agent_d/permissions",
            token=self.admin_token,
            body={"grant": ["approval.decide"]},
        )[:2]
        self.assertEqual(st, 200)

        st, list_d, _ = _http_json(self.base_url, "GET", "/api/approvals", token=bot_d_tok)
        self.assertEqual(st, 200)
        self.assertTrue(any(a["approval_id"] == apr_id for a in list_d["approvals"]))

        st, dec_d, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr_id}/decide",
            token=bot_d_tok,
            body={"decision": "approve", "reason": "looks safe"},
        )
        self.assertEqual(st, 200, dec_d)
        self.assertEqual(dec_d["approval"]["status"], "approved")
        self.assertEqual(dec_d["approval"]["decision_by"], "agent_d")

        # (c) Second approver (admin) trying to decide the same approval -> 410 Gone
        st, dec_second, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr_id}/decide",
            token=self.admin_token,
            body={"decision": "deny"},
        )
        self.assertEqual(st, 410, dec_second)
        self.assertEqual(dec_second["error"]["code"], "gone")

        # (d) Expired approval -> 410 Gone
        expired_row = self.server.approvals.create(
            requester_id="agent_b",
            object_kind="terminal",
            object_id="term_2",
            action="exec",
            ttl_sec=1.0,
            now=time.time() - 60.0,
        )
        st, dec_exp, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{expired_row['approval_id']}/decide",
            token=bot_d_tok,
            body={"decision": "approve"},
        )
        self.assertEqual(st, 410, dec_exp)
        self.assertEqual(dec_exp["error"]["code"], "gone")

    # ── T8: Idempotency-Key deduplication under concurrent / repeated writes ──

    def test_t8_idempotency_key_concurrent_create_and_decide(self):
        idem_headers = {"Idempotency-Key": "idem-create-participant-1"}
        payload = {"participant_id": "agent_idem", "display_name": "Agent Idem"}

        def _call_create(_):
            return _http_json(
                self.base_url,
                "POST",
                "/api/participants",
                token=self.admin_token,
                body=payload,
                headers=idem_headers,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_call_create, range(4)))
        statuses = [r[0] for r in results]
        bodies = [r[1] for r in results]
        self.assertEqual(statuses, [201, 201, 201, 201])
        self.assertTrue(all(b["participant_id"] == "agent_idem" for b in bodies))
        self.assertEqual(len({b["created_at"] for b in bodies}), 1)

        # Idempotent approval decision returns identical 200 receipt on retry (not 410)
        apr = self.server.approvals.create(
            requester_id="agent_idem",
            object_kind="terminal",
            object_id="term_idem",
            action="exec",
        )
        decide_headers = {"Idempotency-Key": "idem-decide-1"}
        st1, d1, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr['approval_id']}/decide",
            token=self.admin_token,
            body={"decision": "approve", "reason": "ok"},
            headers=decide_headers,
        )
        st2, d2, _ = _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr['approval_id']}/decide",
            token=self.admin_token,
            body={"decision": "approve", "reason": "ok"},
            headers=decide_headers,
        )
        self.assertEqual(st1, 200, d1)
        self.assertEqual(st2, 200, d2)
        self.assertEqual(d1, d2)

    # ── T9: Launch compatibility (host.json, Host.connect, cookie binding) & restart persistence ──

    def test_t9_host_json_cookie_binding_and_restart_persistence(self):
        # Write host.json just like server.serve() does and verify Host.connect(start=False)
        addr_path = address_file(self.data_dir)
        addr_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(
            addr_path,
            json.dumps({
                **self.server.state(),
                "token": self.server.token,
                "participant_id": self.server.bootstrap_admin_id,
            }),
            private=True,
        )
        client = Host.connect(start=False)
        self.assertIsNotNone(client)
        self.assertEqual(client.me()["participant_id"], self.server.bootstrap_admin_id)
        self.assertEqual(client.info()["pid"], os.getpid())

        # Create Agent B, issue token, open /?token=<agent_b_token> -> cookie binds ONLY agent_b token
        _, bot_tok, bot_tid = self._create_participant_with_token("agent_persist", "Agent Persist")
        st, _, hdrs = _http_raw(self.base_url, f"/?token={bot_tok}")
        self.assertEqual(st, 200)
        set_cookie = hdrs.get("set-cookie", "")
        self.assertIn(f"harness_ui={bot_tok}", set_cookie)
        self.assertNotIn(self.server.token, set_cookie)

        # Mutate permissions, revoke a token, add ACL rule, and decide an approval before restart
        _, rev_tok, rev_tid = self._create_participant_with_token("agent_rev", "Agent Rev")
        _http_json(
            self.base_url,
            "DELETE",
            f"/api/participants/agent_rev/tokens/{rev_tid}",
            token=self.admin_token,
        )
        _http_json(
            self.base_url,
            "PATCH",
            "/api/participants/agent_persist/permissions",
            token=self.admin_token,
            body={"grant": ["partner.create"]},
        )
        _http_json(
            self.base_url,
            "PATCH",
            f"/api/participants/{self.server.bootstrap_admin_id}/permissions",
            token=self.admin_token,
            body={"revoke": ["partner.delete"]},
        )
        _http_json(
            self.base_url,
            "PUT",
            "/api/acl",
            token=self.admin_token,
            body={
                "object_kind": "terminal",
                "object_id": "term_persist",
                "subject_id": "agent_persist",
                "action": "exec",
                "effect": "allow",
            },
        )
        apr = self.server.approvals.create(
            requester_id="agent_persist",
            object_kind="terminal",
            object_id="term_persist",
            action="exec",
        )
        _http_json(
            self.base_url,
            "POST",
            f"/api/approvals/{apr['approval_id']}/decide",
            token=self.admin_token,
            body={"decision": "deny", "reason": "persisted-deny"},
        )

        # Reopen fresh stores on the same auth.sqlite3 (simulating full service restart)
        db_path = self.data_dir / "app" / "auth.sqlite3"
        auth2 = AuthStore(db_path)
        acl2 = AclStore(db_path)
        apr2 = ApprovalStore(db_path, acl_store=acl2)
        try:
            # ensure_bootstrap_admin must NOT overwrite revoked admin permissions on restart
            admin_after = auth2.ensure_bootstrap_admin()
            self.assertNotIn("partner.delete", admin_after["permissions"])

            p_persist = auth2.verify_token(bot_tok)
            self.assertIsNotNone(p_persist)
            self.assertIn("partner.create", p_persist.permissions)

            # Revoked token remains revoked across restart
            self.assertIsNone(auth2.verify_token(rev_tok))

            # ACL rule persists
            self.assertEqual(
                acl2.evaluate("terminal", "term_persist", "agent_persist", "exec").effect,
                "allow",
            )

            # Approval terminal state persists
            reloaded_apr = apr2.get(apr["approval_id"])
            self.assertEqual(reloaded_apr["status"], "denied")
            self.assertEqual(reloaded_apr["decision_reason"], "persisted-deny")
        finally:
            apr2.close()
            acl2.close()
            auth2.close()

    # ── T10: Static guardrails (single react, zero owner hardcoding in commons & moments) ──

    def test_t10_static_guards_single_react_and_no_owner_special_casing(self):
        # 1. Exact permission count matches v2 Contract §1.4 (10 default + 12 admin = 22)
        self.assertEqual(len(DEFAULT_PARTICIPANT_PERMISSIONS), 10)
        self.assertEqual(len(ADMIN_UNLOCK_PERMISSIONS), 12)
        self.assertEqual(len(PERMISSIONS), 22)

        # 2. Single `def react` and no duplicate `"react"` key in `packages/agent/harness_agent/host.py`
        agent_host_path = _ROOT / "packages" / "agent" / "harness_agent" / "host.py"
        tree = ast.parse(agent_host_path.read_text(encoding="utf-8"), filename=str(agent_host_path))
        react_defs = [
            node.lineno
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "react"
        ]
        self.assertEqual(len(react_defs), 1, f"expected single def react, found at lines {react_defs}")

        for node in tree.body:
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "api" for t in node.targets) and isinstance(node.value, ast.Dict):
                    keys = [k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                    self.assertEqual(keys.count("react"), 1, "duplicate 'react' key in api dict")

        # 3. CommonsSpace._can_manage_room_info grants NO special privilege to literal "owner"
        room_info = {"creator": "alice", "membership_mode": "explicit", "members": ["alice", "owner"]}
        self.assertFalse(CommonsSpace._can_manage_room_info(room_info, "owner"))
        self.assertTrue(CommonsSpace._can_manage_room_info(room_info, "alice"))
        self.assertTrue(CommonsSpace._can_manage_room_info(room_info, "owner", has_manage_override=True))

        # 4. MomentsStore.open_dm uses unified dm:<lo>:<hi> for "owner" and any other participant alike
        mom_root = self.root / "moments_t10"
        mstore = MomentsStore(mom_root)
        post = mstore.publish("a", text="hello world")["moment"]
        dm_owner = mstore.open_dm("owner", post["id"])
        dm_other = mstore.open_dm("b", post["id"])
        self.assertEqual(dm_owner["chat_id"], "dm:a:owner")
        self.assertEqual(dm_other["chat_id"], "dm:a:b")


if __name__ == "__main__":
    unittest.main()
