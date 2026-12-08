"""Regression & contract tests for Module 1 (PR A1):
1. Runtime 1-line capability header derived from live SpaceTable + Cap ∩ Norm.
2. Dynamic `_system_prompt()` / `_native_agent_prompt()` tool parity with registered `_life_tools()`.
3. Stable single `harness-host` MCP bridge spec & transparent reconnect across restarts.
4. Read-only shell probes from `main` into connected folders classified as `read` while writes/deletes stay blocked.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.runtime.decision.messages import strip_clock_header
from harness_agent.places.commons import CommonsSpace
from harness_agent.runtime.life import Life
from harness_agent.places.places import FolderPlace
from harness_agent.runtime.scope import is_readonly_shell_command, resolve_action_targets
from harness_agent.memory.state import Identity
from harness_external_agents.conversation import AcpConversationRun
from harness_external_agents.tool_bridge import ConnectorBridgeServer, HostToolServer


class _DummyChat:
    model = "stub-offline"

    def complete(self, system, messages, **kwargs):
        return {"text": "ok"}


def _spawn_bridge(spec: dict) -> subprocess.Popen:
    env = {item["name"]: item["value"] for item in spec.get("env") or []}
    base_env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "COMSPEC")}
    return subprocess.Popen(
        [spec["command"], *spec.get("args", [])],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**base_env, **env},
    )


def _rpc_send(proc: subprocess.Popen, payload: dict) -> dict:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(payload) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, f"bridge exited early: {proc.stderr.read() if proc.stderr else ''}"
    return json.loads(line)


class TestCapabilitySsotMcpBridgeAndReadonly(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {"HARNESS_DATA": str(self.root / "data"), "HARNESS_HOME": str(self.root / "home")},
        )
        self._env.start()
        self._closables: list = []

    def tearDown(self):
        for obj in reversed(self._closables):
            try:
                obj.close()
            except Exception:
                pass
        self._closables.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, obj):
        self._closables.append(obj)
        return obj

    def test_01_runtime_capability_header_reflects_live_space_table_mode_and_norms(self):
        ident = Identity("neon-cap")
        proj = self.root / "proj_a"
        proj.mkdir()
        commons = self._track(CommonsSpace(self.root / "commons"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False))
        life.places["proj_a"] = FolderPlace(
            {"id": "proj_a", "kind": "folder", "name": "proj_a", "title": "proj_a", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        life.attach_commons(commons)
        life.chats.ensure("place-proj_a", kind="place", title="proj_a", place="proj_a")
        life.chats.ensure(
            "place-commons-room-lounge", kind="place", title="Commons · #Lounge",
            place="commons", thing="room:lounge",
        )
        life.chats.ensure(
            "place-ext-room-1", kind="place", title="Telegram Group",
            place="telegram", thing="group:1",
        )

        # 1. Private project chat: auto vs plan vs autonomous norm
        life.levels["place-proj_a"] = "owner"
        life.chats.update("place-proj_a", mode="auto")
        hdr_auto = life.capability_header("place-proj_a")
        self.assertNotIn("\n", hdr_auto)
        self.assertIn("Capabilities:", hdr_auto)
        self.assertIn("place:proj_a", hdr_auto)
        self.assertIn("trust=private (owner)", hdr_auto)
        self.assertIn("mode=auto", hdr_auto)
        self.assertIn("shell/python", hdr_auto)
        self.assertIn("w=allow", hdr_auto)
        self.assertIn("sub-window", hdr_auto)
        self.assertIn("memory_write=project,global,chat,scoped", hdr_auto)

        life.chats.update("place-proj_a", mode="plan")
        hdr_plan = life.capability_header("place-proj_a")
        self.assertIn("mode=plan", hdr_plan)
        self.assertIn("shell/python(read-only)", hdr_plan)
        self.assertIn("w=refuse", hdr_plan)

        # Scoped norm on own turn tightens capability header live
        life.chats.update("place-proj_a", mode="auto")
        life.levels["place-proj_a"] = "own"
        life.norms.append({
            "id": "n-ro", "place": "proj_a", "mode": "no_autonomous_write",
            "action": "deny", "status": "active", "by": "owner", "rule": "read-only",
        })
        hdr_norm = life.capability_header("place-proj_a")
        self.assertIn("trust=private (own)", hdr_norm)
        self.assertIn("shell/python(read-only)", hdr_norm)
        self.assertIn("w=refuse", hdr_norm)

        # 2. Local Commons vs external shared room
        life.levels["place-commons-room-lounge"] = "other"
        hdr_commons = life.capability_header("place-commons-room-lounge")
        self.assertIn("setting=shared_room (commons:room:lounge)", hdr_commons)
        self.assertNotIn("mouth-only", hdr_commons)
        self.assertIn("trust=local-commons (other)", hdr_commons)
        self.assertIn("exec=none (room/host tools only)", hdr_commons)
        self.assertIn("tools=", hdr_commons)
        self.assertIn("set_presence", hdr_commons)
        self.assertIn("intend(handoff-only)", hdr_commons)
        self.assertIn("memory_write=chat,global,scoped(shared)", hdr_commons)

        life.levels["place-ext-room-1"] = "other"
        hdr_ext = life.capability_header("place-ext-room-1")
        self.assertIn("setting=shared_room (telegram:group:1)", hdr_ext)
        self.assertNotIn("mouth-only", hdr_ext)
        self.assertIn("trust=external-shared (other)", hdr_ext)
        self.assertIn("exec=none (room/host tools only)", hdr_ext)
        self.assertNotIn("set_presence", hdr_ext)
        self.assertIn("memory_write=chat(shared)", hdr_ext)

        # 3. Turn context places Capabilities right after Current time, preserved by strip_clock_header
        sess = life._session("place-proj_a")
        tctx = sess._turn_context()
        clock_line, body = strip_clock_header(tctx)
        self.assertTrue(clock_line.startswith("Current time:"))
        self.assertTrue(body.startswith("Capabilities:"), f"expected Capabilities at top of turn context body, got: {body[:120]}")

    def test_02_system_prompt_and_native_prompt_match_registered_tools_exactly(self):
        ident = Identity("neon-parity")
        commons = self._track(CommonsSpace(self.root / "commons-2"))
        commons.start()
        life = self._track(Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False))
        life.attach_commons(commons)
        life.chats.ensure(
            "place-commons-room-lounge", kind="place", title="Commons · #Lounge",
            place="commons", thing="room:lounge",
        )

        # Under authority="other" in Commons: stripped privileged tools MUST NOT be advertised
        # in native-tools _system_prompt(), <python> _system_prompt(), or _native_agent_prompt().
        # `intend` IS mounted in restricted add-only peer-handoff mode, and `set_presence` IS mounted
        # in local trusted Commons rooms (while stripped in external shared rooms).
        sess = life._session("place-commons-room-lounge")
        sess.authority = "other"
        registered = set(sess._life_tools().keys())
        self.assertIn("intend", registered)
        self.assertIn("set_presence", registered)
        stripped = (
            "state", "chat", "tree_evolve", "open_preview", "app_update", "contribute",
            "note_parent", "persona", "learn_skill", "run_skill", "history", "norm",
            "feeds", "showcase", "place_policy", "calendar", "act", "write_artifact",
        )
        for name in stripped:
            self.assertNotIn(name, registered)

        # Native tools (OpenAI / DeepSeek HTTP API)
        sess._task_run = SimpleNamespace(native_agent=False, uses_native_tools=True)
        prompt_native_tools = sess._system_prompt()
        for name in stripped:
            self.assertNotIn(f"life__{name}", prompt_native_tools, f"leaked stripped life__{name} in native-tools prompt")
        self.assertIn("life__commons", prompt_native_tools)
        self.assertIn("life__send", prompt_native_tools)
        self.assertIn("life__react", prompt_native_tools)
        self.assertIn("life__set_presence", prompt_native_tools)
        self.assertIn("life__intend", prompt_native_tools)

        # <python> XML mode
        sess._task_run = SimpleNamespace(native_agent=False, uses_native_tools=False)
        prompt_python = sess._system_prompt()
        for name in stripped:
            self.assertNotIn(f"life.{name}", prompt_python, f"leaked stripped life.{name} in python prompt")
        self.assertIn("life.commons", prompt_python)
        self.assertIn("life.send", prompt_python)
        self.assertIn("life.set_presence", prompt_python)

        # Native ACP mode
        sess._task_run = SimpleNamespace(native_agent=True, uses_native_tools=False)
        prompt_acp = sess._native_agent_prompt()
        for name in stripped:
            self.assertNotIn(f"life__{name}", prompt_acp, f"leaked stripped life__{name} in ACP prompt")
        self.assertIn("life__commons", prompt_acp)
        self.assertIn("life__set_presence", prompt_acp)
        self.assertIn("end_turn_silent", prompt_acp)

        # External shared room strips `set_presence` under both `other` and `owner`
        life.chats.ensure(
            "place-ext-room-1", kind="place", title="Telegram · Group",
            place="telegram", thing="group:1",
        )
        ext_sess = life._session("place-ext-room-1")
        ext_sess.place = {"id": "telegram", "title": "Telegram · Group", "thing": "group:1", "others": True, "verbs": {}}
        ext_sess.bound_place = "telegram"
        ext_sess.authority = "other"
        self.assertNotIn("set_presence", ext_sess._life_tools())
        ext_sess._task_run = SimpleNamespace(native_agent=False, uses_native_tools=True)
        self.assertNotIn("life__set_presence", ext_sess._system_prompt())

        # Under authority="owner" in Commons: shared-room-blocked tools stay hidden too
        sess.authority = "owner"
        owner_reg = set(sess._life_tools().keys())
        for shared_blocked in (
            "chat", "note_parent", "persona", "open_preview", "app_update", "contribute", "act",
            "tree_evolve", "learn_skill", "run_skill", "calendar", "state", "place_policy",
        ):
            self.assertNotIn(shared_blocked, owner_reg)
        sess._task_run = SimpleNamespace(native_agent=False, uses_native_tools=True)
        owner_prompt = sess._system_prompt()
        for shared_blocked in (
            "chat", "note_parent", "persona", "open_preview", "app_update", "contribute", "act",
            "tree_evolve", "learn_skill", "run_skill", "calendar", "state", "place_policy",
        ):
            self.assertNotIn(f"life__{shared_blocked}", owner_prompt)

    def test_03_stable_single_mcp_bridge_spec_and_live_reconnect_across_restarts(self):
        bridge_file = self.root / "run" / "host-bridge.json"
        s1 = HostToolServer({"life": {"ping": lambda: "from-s1"}}, bridge_file=bridge_file)
        spec1 = s1.mcp_server_spec()
        proc = _spawn_bridge(spec1)
        s2 = None
        try:
            init = _rpc_send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
            self.assertEqual(init["result"]["serverInfo"]["name"], "harness-host")
            r1 = _rpc_send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "life__ping", "arguments": {}}})
            self.assertFalse(r1["result"]["isError"])
            self.assertEqual(r1["result"]["content"][0]["text"], "from-s1")

            # Simulate restart/hibernation: close s1 and start s2 on a brand-new random port & token
            # pointing at the exact same stable `bridge_file`.
            s1.close()
            s2 = HostToolServer({"life": {"ping": lambda: "from-s2", "pong": lambda: "ok"}}, bridge_file=bridge_file)
            spec2 = s2.mcp_server_spec()

            # Spec MUST be byte-for-byte identical so ACP clients never mint `harness-host_<new_hash>`!
            self.assertEqual(spec1, spec2)
            self.assertEqual(spec2["name"], "harness-host")
            env_names = {item["name"] for item in spec2["env"]}
            self.assertIn("HARNESS_BRIDGE_FILE", env_names)
            self.assertNotIn("HARNESS_BRIDGE_URL", env_names)
            self.assertNotIn("HARNESS_BRIDGE_TOKEN", env_names)

            # The SAME already-running stdio bridge subprocess reconnects seamlessly to s2!
            listed = _rpc_send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
            names = {row["name"] for row in listed["result"]["tools"]}
            self.assertEqual(names, {"life__ping", "life__pong"})
            r2 = _rpc_send(proc, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "life__ping", "arguments": {}}})
            self.assertFalse(r2["result"]["isError"])
            self.assertEqual(r2["result"]["content"][0]["text"], "from-s2")
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            s1.close()
            if s2 is not None:
                s2.close()

        # Verify ConnectorBridgeServer also emits invariant specs with bridge_file
        conn_file = self.root / "run" / "connector-bridge.json"
        c1 = ConnectorBridgeServer({"docs": {"command": "echo"}}, bridge_file=conn_file)
        cspec1 = c1.mcp_server_specs()
        c1.close()
        c2 = ConnectorBridgeServer({"docs": {"command": "echo"}}, bridge_file=conn_file)
        try:
            cspec2 = c2.mcp_server_specs()
            self.assertEqual(cspec1, cspec2)
        finally:
            c2.close()

        # Verify AcpConversationRun._mcp_server_specs() deduplicates and stays invariant across reopens
        cfg = SimpleNamespace(main={"agent": "antigravity", "model": "default"}, runtime={})
        conv = AcpConversationRun(cfg, self.root / "acp-conv", ["fake"], cwd=self.root / "acp-conv" / "ws")
        try:
            conv._tool_server = HostToolServer({"life": {"a": lambda: 1}}, bridge_file=conv.directory / "host-bridge.json")
            first_specs = conv._mcp_server_specs()
            conv._tool_server.close()
            conv._tool_server = HostToolServer({"life": {"a": lambda: 2}}, bridge_file=conv.directory / "host-bridge.json")
            second_specs = conv._mcp_server_specs()
            self.assertEqual(len(first_specs), 1)
            self.assertEqual(first_specs, second_specs)
        finally:
            if conv._tool_server is not None:
                conv._tool_server.close()

    def test_04_readonly_shell_probes_from_main_to_connected_folder_allowed_and_writes_blocked(self):
        ident = Identity("neon-ro")
        proj = self.root / "proj_a"
        proj.mkdir()
        (proj / "README.md").write_text("hello", encoding="utf-8")
        life = self._track(Life(ident, model=lambda *a, **k: _DummyChat(), orient_on_start=False))
        life.places["proj_a"] = FolderPlace(
            {"id": "proj_a", "kind": "folder", "name": "proj_a", "title": "proj_a", "folder": str(proj), "proactive": "do"},
            lambda *_: None,
        )
        home_row = life._home_place_row()

        asked: list[dict] = []
        life.approvals.ask = lambda chat, what, **kw: (asked.append({"chat": chat, "what": what, **kw}) or ("denied", "trapped"))

        readonly_probes = [
            f'Test-Path "{proj / "README.md"}"',
            f'Get-ChildItem "{proj}" | Select-Object -First 10',
            f'if (Test-Path "{proj}") {{ Get-ChildItem "{proj}" | Select-Object Name }}',
            f'(Get-ChildItem "{proj}").Count',
            f'ls -la "{proj}" 2>/dev/null',
            f'dir "{proj}"',
            f'git -C "{proj}" status -sb',
            f'git -C "{proj}" log -n 5 --format="%h -> %s"',
            f'git -C "{proj}" diff --stat',
            f'git -C "{proj}" worktree list',
            f'rg "model " "{proj}"',
            f'rg "mcp " "{proj}"',
            f'Select-String -Path "{proj}\\*.md" -Pattern "norm "',
        ]
        table = life._space_table("main", home_row)
        for level in ("own", "owner"):
            life.levels["main"] = level
            for cmd in readonly_probes:
                self.assertTrue(is_readonly_shell_command(cmd), f"expected read-only: {cmd}")
                targets = resolve_action_targets(table, {"tool": "run_command", "input": {"command": cmd}}, {"effect": "change", "verb": "run"})
                self.assertTrue(all(t.effect == "read" for t in targets), f"non-read target on {cmd}: {targets}")
                ok, reason = life._mediate_approval("main", home_row, {"tool": "run_command", "input": {"command": cmd}})
                self.assertTrue(ok, f"read-only probe blocked under {level} for {cmd!r}: {reason}")
        self.assertEqual(asked, [])

        # Mutating / deleting probes against connected folder from `main` MUST remain refused!
        mutating_cmds = [
            f'if (Test-Path "{proj}") {{ Remove-Item "{proj / "README.md"}" }}',
            f'git -C "{proj}" branch -D feature',
            f'git -C "{proj}" checkout -- README.md',
            f'git -C "{proj}" worktree add "{proj / "wt"}" main',
            f'Get-ChildItem "{proj}" | ForEach-Object {{ Remove-Item $_.FullName }}',
            f'echo hi > "{proj / "out.txt"}"',
        ]
        for level in ("own", "owner"):
            life.levels["main"] = level
            for cmd in mutating_cmds:
                self.assertFalse(is_readonly_shell_command(cmd), f"mutating cmd misclassified as read-only: {cmd}")
                ok, reason = life._mediate_approval("main", home_row, {"tool": "run_command", "input": {"command": cmd}})
                self.assertFalse(ok, f"mutating cmd falsely allowed under {level}: {cmd}")
                self.assertIn("proj_a", reason, f"expected proj_a ownership hint on {cmd}, got: {reason}")
        self.assertEqual(asked, [])


if __name__ == "__main__":
    unittest.main()
