"""Regression tests for PR A2:
1. Per-session SharedAcpPeer isolation when host_tools / connector bridges are attached
   (zero cross-window MCP cross-talk, zero duplicate harness-host_<hash>, clean teardown,
   stable host-bridge.json reuse on restart/restore, and 1,450 B per-tool schema cap).
2. End-to-end ACP permission mediation (`AcpConversationRun.on_acp_permission` ->
   `Life._mediate_approval` -> `scope.resolve_action_targets`) preserving verified read-only
   shell probes and consistent target-place policies (proactive='do' vs 'learn').
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "external-agents"),
    str(_ROOT / "tests"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import approval as approval_ssot
from harness_agent.places.chats import MAIN
from harness_agent.runtime.life import Life
from harness_agent.places.places import FolderPlace, add as add_place
from harness_agent.runtime.scope import Space, SpaceTable, resolve_action_targets
from harness_agent.memory.state import Identity
from harness_external_agents.acp_runtime import SharedPeerPool
from harness_external_agents.conversation import AcpConversationRun
from harness_external_agents.tool_bridge import DEFAULT_MAX_TOOL_SCHEMA_BYTES, HostToolServer
from test_acp_conversation_run import ACP_STUB, _DummyConfig


class _FakeModel:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        return {"text": "ok"}


class TestAcpPeerIsolationAndReadonlyProbe(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._old_data = os.environ.get("HARNESS_DATA")
        self._old_home = os.environ.get("HARNESS_HOME")
        os.environ["HARNESS_DATA"] = str(self.root / "data")
        os.environ["HARNESS_HOME"] = str(self.root / "home")
        self.stub = self.root / "acp_stub.py"
        self.stub.write_text(ACP_STUB, encoding="utf-8")
        self.log_path = self.root / "stub.jsonl"
        self.behavior_path = self.root / "behavior.json"
        self.pool = SharedPeerPool()
        self._lives: list[Life] = []

    def tearDown(self):
        self.pool.close_all()
        for life in self._lives:
            try:
                life.close()
            except Exception:
                pass
        if self._old_data is None:
            os.environ.pop("HARNESS_DATA", None)
        else:
            os.environ["HARNESS_DATA"] = self._old_data
        if self._old_home is None:
            os.environ.pop("HARNESS_HOME", None)
        else:
            os.environ["HARNESS_HOME"] = self._old_home
        self._tmp.cleanup()

    def _events(self) -> list[dict]:
        if not self.log_path.is_file():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _start_run(self, run: AcpConversationRun) -> threading.Thread:
        ready = threading.Event()
        run.trace.subscribe(lambda row: ready.set() if row.get("event") == "state" and row.get("status") == "IDLE" else None)
        thread = threading.Thread(target=run.run, daemon=True)
        thread.start()
        self.assertTrue(ready.wait(timeout=15), f"run did not become IDLE: {run.summary}")
        return thread

    def test_scoped_acp_peers_isolate_host_tools_and_release_on_teardown(self):
        proj = self.root / "proj"
        proj.mkdir()
        dir_main = self.root / "sessions" / "main" / "run"
        dir_child = self.root / "sessions" / "child" / "run"
        main_calls: list[tuple] = []
        child_calls: list[tuple] = []

        run_main = AcpConversationRun(
            _DummyConfig(),
            dir_main,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=proj,
            peer_pool=self.pool,
        )
        run_main.host_tools = {
            "life": {"remember": lambda key, text: main_calls.append(("main", key, text)) or {"from": "main"}}
        }

        run_child = AcpConversationRun(
            _DummyConfig(),
            dir_child,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=proj,
            peer_pool=self.pool,
        )
        run_child.host_tools = {
            "life": {"remember": lambda key, text: child_calls.append(("child", key, text)) or {"from": "child"}}
        }

        done_main = threading.Event()
        done_child = threading.Event()
        run_main.on_turn_done = lambda r, res: done_main.set()
        run_child.on_turn_done = lambda r, res: done_child.set()

        t_main = self._start_run(run_main)
        t_child = self._start_run(run_child)
        try:
            # Two different session directories MUST NOT share the same SharedAcpPeer.
            self.assertIsNotNone(run_main._shared_peer)
            self.assertIsNotNone(run_child._shared_peer)
            self.assertIsNot(run_main._shared_peer, run_child._shared_peer)
            self.assertEqual(len(self.pool._peers), 2)

            # Each session invokes its own harness-host bridge with zero cross-window leakage.
            run_main.send_message("DO_MCP_TOOL")
            run_child.send_message("DO_MCP_TOOL")
            self.assertTrue(done_main.wait(timeout=15))
            self.assertTrue(done_child.wait(timeout=15))
            self.assertEqual(main_calls, [("main", "color", "blue")])
            self.assertEqual(child_calls, [("child", "color", "blue")])

            # Both session/new specs register canonical "harness-host" with distinct bridge files.
            new_reqs = [e for e in self._events() if e.get("method") == "session/new"]
            self.assertEqual(len(new_reqs), 2)
            bridge_files = set()
            for req in new_reqs:
                specs = req["params"]["mcpServers"]
                self.assertEqual(len(specs), 1)
                self.assertEqual(specs[0]["name"], "harness-host")
                env_map = {item["name"]: item["value"] for item in specs[0]["env"]}
                bridge_files.add(Path(env_map["HARNESS_BRIDGE_FILE"]).resolve())
            self.assertEqual(
                bridge_files,
                {(dir_main / "host-bridge.json").resolve(), (dir_child / "host-bridge.json").resolve()},
            )

            # Closing child releases its dedicated peer from the pool while main stays alive.
            run_child.close()
            t_child.join(timeout=5)
            self.assertEqual(len(self.pool._peers), 1)
        finally:
            run_main.close()
            t_main.join(timeout=5)
            run_child.close()
            t_child.join(timeout=5)

        self.assertEqual(len(self.pool._peers), 0)

        # Restarting in the same directory reuses the exact stable host-bridge.json path.
        saved = json.loads((dir_main / "conversation.json").read_text(encoding="utf-8"))
        run_main_2 = AcpConversationRun(
            _DummyConfig(),
            dir_main,
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=proj,
            restore=saved,
            peer_pool=self.pool,
        )
        run_main_2.host_tools = {
            "life": {"remember": lambda key, text: main_calls.append(("main2", key, text)) or {"from": "main2"}}
        }
        done_main_2 = threading.Event()
        run_main_2.on_turn_done = lambda r, res: done_main_2.set()
        t_main_2 = self._start_run(run_main_2)
        try:
            spec = run_main_2._tool_server.mcp_server_spec()
            self.assertEqual(spec["name"], "harness-host")
            env_map = {item["name"]: item["value"] for item in spec["env"]}
            self.assertEqual(Path(env_map["HARNESS_BRIDGE_FILE"]).resolve(), (dir_main / "host-bridge.json").resolve())
            run_main_2.send_message("DO_MCP_TOOL")
            self.assertTrue(done_main_2.wait(timeout=15))
            self.assertEqual(main_calls[-1], ("main2", "color", "blue"))
        finally:
            run_main_2.close()
            t_main_2.join(timeout=5)
        self.assertEqual(len(self.pool._peers), 0)

    def test_tool_schema_cap_default_is_1450_bytes(self):
        self.assertEqual(DEFAULT_MAX_TOOL_SCHEMA_BYTES, 1_450)
        life = Life(Identity("default"), model=lambda *a, **k: _FakeModel(), orient_on_start=False)
        life.start()
        self._lives.append(life)
        sess = life._session(MAIN)
        fake_run = type("FakeRun", (), {"browser_acquirer": lambda: None, "native_agent": False})()
        srv = HostToolServer(sess._host_tools(fake_run))
        try:
            for d in srv.list_descriptors():
                sz = len(json.dumps(d, ensure_ascii=False).encode("utf-8"))
                self.assertLessEqual(sz, 1_450, f"{d['name']} exceeded 1450 B ({sz} B)")
        finally:
            srv.close()

    def test_acp_permission_allows_readonly_shell_probes_and_refuses_mutations_on_connected_place(self):
        repo_dir = self.root / "harness-policy"
        repo_dir.mkdir()
        (repo_dir / "README.md").write_text("hi\n", encoding="utf-8")

        identity = Identity("neon")
        add_place(identity, "folder", id="harness-policy", title="harness-policy", folder=str(repo_dir), proactive="do")
        life = Life(identity, model=lambda *a, **k: _FakeModel(), orient_on_start=False)
        life.start()
        self._lives.append(life)
        life.levels[MAIN] = "owner"

        run = AcpConversationRun(
            _DummyConfig(),
            self.root / "run-perm",
            [sys.executable, str(self.stub), str(self.log_path), str(self.behavior_path)],
            cwd=identity.workspace_dir(),
            peer_pool=self.pool,
        )
        run.approval_handler = life._session_approval(MAIN, None)

        decisions: list[tuple[str, str | None]] = []
        answered = threading.Event()

        def _capture_reply(identifier, option_id: str | None) -> None:
            decisions.append((str(identifier), option_id))
            answered.set()

        run._reply_permission = _capture_reply

        def ask_shell(call_id: str, cmd: str) -> str | None:
            answered.clear()
            run.on_acp_permission(
                call_id,
                {
                    "toolCall": {
                        "toolCallId": call_id,
                        "kind": "execute",
                        "title": "Run shell command",
                        "rawInput": {"command": cmd},
                    },
                    "options": [
                        {"optionId": "allow_once", "kind": "allow_once"},
                        {"optionId": "reject_once", "kind": "reject_once"},
                    ],
                },
            )
            self.assertTrue(answered.wait(timeout=5), f"permission {call_id} did not resolve")
            return decisions[-1][1]

        # Read-only shell probes pointing at connected folder from main MUST be allowed.
        self.assertEqual(ask_shell("c1", f'git -C "{repo_dir}" log -n 5 --oneline'), "allow_once")
        self.assertEqual(ask_shell("c2", f'Test-Path "{repo_dir}"'), "allow_once")
        self.assertEqual(ask_shell("c3", f'ls "{repo_dir}"'), "allow_once")

        # Reversible mutations on a proactive='do' connected folder from main are consistently allowed.
        self.assertEqual(ask_shell("c4", f'git -C "{repo_dir}" commit -m "ok"'), "allow_once")

        # On an autonomous `own` turn, a target folder with proactive='learn' MUST still refuse mutations/deletes.
        ro_dir = self.root / "readonly-proj"
        ro_dir.mkdir()
        (ro_dir / "README.md").write_text("hi\n", encoding="utf-8")
        add_place(identity, "folder", id="readonly-proj", title="readonly-proj", folder=str(ro_dir), proactive="learn")
        life.places["readonly-proj"] = FolderPlace(
            {"id": "readonly-proj", "kind": "folder", "title": "readonly-proj", "folder": str(ro_dir), "proactive": "learn"},
            lambda *_: None,
        )
        life.levels[MAIN] = "own"
        self.assertEqual(ask_shell("c5", f'git -C "{ro_dir}" log -n 5 --oneline'), "allow_once")
        self.assertEqual(ask_shell("c6", f'git -C "{ro_dir}" commit -m "nope"'), "reject_once")
        self.assertEqual(ask_shell("c7", f'rm "{ro_dir / "README.md"}"'), "reject_once")
        self.assertTrue(any("learn" in r.get("reason", "").lower() for r in run._turn_refusals))

    def test_scope_resolve_ignores_coarse_change_effect_but_preserves_explicit_strict_effects(self):
        ws_dir = self.root / "ws"
        ws_dir.mkdir()
        repo_dir = self.root / "proj"
        repo_dir.mkdir()
        ws_space = Space(
            id="workspace",
            kind="workspace",
            root=os.path.normcase(os.path.abspath(str(ws_dir))),
            proactive="do",
            own_place=True,
            name="workspace",
            quota_enforced=True,
        )
        proj_space = Space(
            id="proj",
            kind="folder",
            root=os.path.normcase(os.path.abspath(str(repo_dir))),
            proactive="do",
            own_place=False,
            name="proj",
            place_id="proj",
        )
        table = SpaceTable.build(
            default_space=ws_space,
            rooted_spaces=(ws_space, proj_space),
            default_cwd=ws_dir,
        )

        # Coarse default effect="change" must NOT override verified read-only shell probe.
        req_ro = {
            "kind": "shell",
            "effect": "change",
            "input": {"command": f'git -C "{repo_dir}" log -n 5 --oneline'},
        }
        presented_ro = approval_ssot.present(req_ro)
        targets_ro = resolve_action_targets(table, req_ro, presented_ro)
        self.assertTrue(all(t.effect == "read" for t in targets_ro), targets_ro)

        # Explicit strict effect="delete" MUST still be preserved.
        req_strict = {
            "kind": "shell",
            "effect": "delete",
            "input": {"command": f'git -C "{repo_dir}" log -n 5 --oneline'},
        }
        presented_strict = approval_ssot.present(req_strict)
        targets_strict = resolve_action_targets(table, req_strict, presented_strict)
        self.assertTrue(any(t.effect == "delete" for t in targets_strict), targets_strict)


if __name__ == "__main__":
    unittest.main()
