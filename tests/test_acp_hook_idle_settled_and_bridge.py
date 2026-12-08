"""Regression and contract tests for:
1. Shared SSOT (`approval.HARNESS_EPHEMERAL_ACP_HOOK_PATHS` / `is_ephemeral_acp_hook_path`)
   matching `bt_hook.BTHookSessionConfig._workspace_target_relpath()` across all non-Claude
   ACP vendors (`codex`, `gemini`, `agy`, `cursor`).
2. `Life._workspace_snapshot()`, `FolderPlace._snapshot()`, and `places._ignored_rel()`
   excluding Harness-managed ephemeral ACP hook configs (and their atomic `.tmp` siblings)
   while still detecting real user edits including other files inside `.agents/`.
3. End-to-end silent `active_idle` wake on `Life` (both personal workspace and bound
   `FolderPlace`) latching `_idle_settled=True` with `decision="silent_done"`,
   `idle_quiet=True`, and zero `chat.quiet` review queued when ephemeral ACP hook files are
   written mid-turn — contrasted with a real file write (`notes/real.md`) yielding
   `decision="acted"` and `_idle_settled=False`.
4. `AcpConversationRun._sync_isolated_agents_md()` byte-for-byte idempotency so identical
   content never bumps `AGENTS.md` or `.gemini/settings.json` mtime.
5. `approval.is_host_bridge_tool()` parity for Antigravity `default_api:` tool names.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(ROOT / "tests"),
    str(ROOT / "src"),
    str(ROOT / "packages" / "agent"),
    str(ROOT / "packages" / "external-agents"),
    str(ROOT / "packages" / "workspace"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness.sdk import TaskConfig, approval  # noqa: E402
from harness_agent.runtime.life import Job, Life, MAIN  # noqa: E402
from harness_agent.places.places import FolderPlace, _ignored_rel  # noqa: E402
from harness_agent.memory.state import Identity  # noqa: E402
from harness_external_agents.bt_hook import BTHookSessionConfig, SUPPORTED_VENDORS  # noqa: E402
from harness_external_agents.conversation import AcpConversationRun  # noqa: E402
from test_agent_life import NoTasks, Recorder  # noqa: E402


class _Clock:
    def __init__(self, start: float = 1_796_400_000.0):
        self.now = float(start)

    def __call__(self) -> float:
        return self.now


class EphemeralAcpHookSsotAndSnapshotTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_HOME": str(self.root / "home"),
                "HARNESS_DATA": str(self.root / "data"),
            },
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

    def _make_life(self, name: str = "neon-acp-idle") -> tuple[Life, Identity, _Clock]:
        clock = _Clock()
        ident = Identity(name)
        ident.set_setting("daily_budget", 0.0)
        ident.set_setting("proactive", "on")
        life = self._track(
            Life(
                ident,
                model=lambda *_a, **_kw: Recorder([]),
                tasks=lambda _row: NoTasks(),
                clock=clock,
                orient_on_start=False,
            )
        )
        return life, ident, clock

    def test_01_ssot_parity_with_bt_hook_vendors_and_path_normalization(self):
        non_claude = SUPPORTED_VENDORS - {"claude"}
        self.assertEqual(non_claude, {"codex", "gemini", "agy", "cursor"})

        session_dir = self.root / "sess"
        cwd = self.root / "cwd"
        bt_hook_relpaths = frozenset(
            BTHookSessionConfig(
                vendor=vendor,
                cwd=cwd,
                session_dir=session_dir,
                action_guard=lambda *_: None,
            )
            ._workspace_target_relpath()
            .as_posix()
            for vendor in sorted(non_claude)
        )
        self.assertEqual(approval.HARNESS_EPHEMERAL_ACP_HOOK_PATHS, bt_hook_relpaths)

        for rel in approval.HARNESS_EPHEMERAL_ACP_HOOK_PATHS:
            self.assertTrue(approval.is_ephemeral_acp_hook_path(rel), rel)
            self.assertTrue(approval.is_ephemeral_acp_hook_path(rel.replace("/", "\\")), rel)
            self.assertTrue(approval.is_ephemeral_acp_hook_path(f"./{rel}"), rel)
            self.assertTrue(approval.is_ephemeral_acp_hook_path(f"/{rel}"), rel)
            parent, fname = rel.rsplit("/", 1)
            self.assertTrue(
                approval.is_ephemeral_acp_hook_path(f"{parent}/.{fname}.12345.deadbeef.tmp"),
                f"bt_hook atomic tmp sibling for {rel}",
            )
            self.assertTrue(
                approval.is_ephemeral_acp_hook_path(f"{parent}\\.{fname}.abc123.tmp"),
                f"windows atomic tmp sibling for {rel}",
            )

        for non_ephemeral in (
            "",
            ".agents/skills/foo.md",
            ".agents/hooks.json.bak",
            ".agents/hooks.json.tmp",
            ".agents/.hooks.json.dir/nested.tmp",
            ".codex/config.toml",
            ".gemini/notes.md",
            ".cursor/rules.mdc",
            "subdir/.agents/hooks.json",
            "notes/real.md",
        ):
            self.assertFalse(approval.is_ephemeral_acp_hook_path(non_ephemeral), non_ephemeral)

    def test_02_workspace_and_folder_snapshots_and_ignored_rel_exclude_only_ephemeral_hooks(self):
        life, ident, _ = self._make_life("neon-snap")
        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "notes").mkdir(parents=True, exist_ok=True)
        (ws / "notes" / "keep.md").write_text("hello\n", encoding="utf-8")
        (ws / ".agents" / "skills").mkdir(parents=True, exist_ok=True)
        (ws / ".agents" / "skills" / "foo.md").write_text("skill\n", encoding="utf-8")

        place = FolderPlace(
            {"id": "proj", "kind": "folder", "folder": str(ws)},
            tell=lambda *_a, **_kw: None,
        )

        ws_before = life._workspace_snapshot(MAIN)
        fp_before = place._snapshot()
        self.assertIn("notes/keep.md", ws_before)
        self.assertIn(".agents/skills/foo.md", ws_before)
        self.assertIn("notes/keep.md", fp_before)
        self.assertIn(".agents/skills/foo.md", fp_before)

        # Write all 4 ephemeral hook files plus an atomic tmp sibling
        ephemeral_paths = (
            ".agents/hooks.json",
            ".codex/hooks.json",
            ".gemini/settings.json",
            ".cursor/hooks.json",
        )
        for rel in ephemeral_paths:
            target = ws / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('{"hooks": {}}\n', encoding="utf-8")
            self.assertTrue(_ignored_rel(rel), rel)
            self.assertTrue(_ignored_rel(rel.replace("/", "\\")), rel)
            parent, fname = rel.rsplit("/", 1)
            tmp_rel = f"{parent}/.{fname}.9999.a1b2c3d4.tmp"
            (ws / tmp_rel).write_text("tmp", encoding="utf-8")
            self.assertTrue(_ignored_rel(tmp_rel), tmp_rel)

        self.assertFalse(_ignored_rel(".agents/skills/foo.md"))
        self.assertFalse(_ignored_rel("notes/real.md"))

        ws_after_hooks = life._workspace_snapshot(MAIN)
        fp_after_hooks = place._snapshot()
        self.assertEqual(ws_after_hooks, ws_before, "ephemeral ACP hooks must not change Life._workspace_snapshot")
        self.assertEqual(fp_after_hooks, fp_before, "ephemeral ACP hooks must not change FolderPlace._snapshot")

        # Real edit inside `.agents/skills/foo.md` MUST still be detected
        (ws / ".agents" / "skills" / "foo.md").write_text("skill updated v2\n", encoding="utf-8")
        self.assertNotEqual(life._workspace_snapshot(MAIN), ws_before)
        self.assertNotEqual(place._snapshot(), fp_before)

        # Real new file in workspace MUST still be detected
        ws_after_skill = life._workspace_snapshot(MAIN)
        fp_after_skill = place._snapshot()
        (ws / "notes" / "real.md").write_text("real work\n", encoding="utf-8")
        self.assertNotEqual(life._workspace_snapshot(MAIN), ws_after_skill)
        self.assertNotEqual(place._snapshot(), fp_after_skill)

    def test_03_e2e_silent_active_idle_wake_ignores_ephemeral_hooks_and_detects_real_write(self):
        life, ident, _ = self._make_life("neon-idle-e2e")
        ws = ident.workspace_dir()
        ws.mkdir(parents=True, exist_ok=True)

        # Also bind a FolderPlace chat so both `workspace_mutated` and `folder_mutated` paths run end-to-end.
        proj_dir = self.root / "project_folder"
        proj_dir.mkdir(parents=True, exist_ok=True)
        folder_place = FolderPlace(
            {"id": "proj-place", "kind": "folder", "folder": str(proj_dir)},
            tell=lambda *_a, **_kw: None,
        )
        life.places["proj-place"] = folder_place
        folder_chat = "place-proj-place"
        life.chats.ensure(folder_chat, kind="place", title="Project Place", place="proj-place")

        ephemeral_paths = (
            ".agents/hooks.json",
            ".codex/hooks.json",
            ".gemini/settings.json",
            ".cursor/hooks.json",
        )
        for chat, target_root in ((MAIN, ws), (folder_chat, proj_dir)):
            life._idle_settled = False
            sess = life._session(chat)

            def _hook_only_wake(why, recent, summary=None, extra_context=None, _root=target_root, _sess=sess):
                for rel in ephemeral_paths:
                    p = _root / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text('{"harness-bt-hook-bt-1": {}}\n', encoding="utf-8")
                _sess._last_private_outcome = "quiet check"
                _sess._silent_tool_note = "nothing to do"
                return None

            with mock.patch.object(sess, "wake", side_effect=_hook_only_wake):
                job = Job(
                    "wake",
                    chat,
                    why=["active_idle"],
                    whose="own",
                    node="active_idle",
                    settle_on_quiet=True,
                )
                life._submit(job)
                self.assertTrue(job.done.wait(timeout=5.0), f"{chat}: wake job did not complete")
                res = job.result

            self.assertIsInstance(res, dict)
            self.assertFalse(res.get("substantive"), f"{chat}: ephemeral hook writes must not be substantive")
            self.assertTrue(res.get("idle_quiet"), f"{chat}: expected idle_quiet=True")
            self.assertTrue(life._idle_settled, f"{chat}: expected _idle_settled=True")
            self.assertNotIn(chat, life.learning.reviews, f"{chat}: must not queue chat.quiet review")

            traces = [r for r in life.compiler.trace.read() if r.get("chat") == chat]
            self.assertTrue(traces, f"{chat}: expected compiler wake trace entry")
            self.assertEqual(traces[-1].get("decision"), "silent_done")

            # Verify zero chat_quiet items queued in inbox
            inbox_items = []
            while not life.inbox.empty():
                inbox_items.append(life.inbox.get_nowait())
            quiet_items = [it for it in inbox_items if it[0] == "chat_quiet" and it[1] == chat]
            self.assertEqual(quiet_items, [], f"{chat}: expected zero chat.quiet queued")

        # Contrast: real file write mid-turn (`notes/real.md`) MUST yield decision="acted" & _idle_settled=False
        life._idle_settled = True
        sess_main = life._session(MAIN)

        def _real_write_wake(why, recent, summary=None, extra_context=None):
            real_path = ws / "notes" / "real.md"
            real_path.parent.mkdir(parents=True, exist_ok=True)
            real_path.write_text("genuine progress\n", encoding="utf-8")
            sess_main._last_private_outcome = "wrote notes/real.md"
            sess_main._silent_tool_note = "wrote notes/real.md"
            return None

        with mock.patch.object(sess_main, "wake", side_effect=_real_write_wake):
            job_real = Job(
                "wake",
                MAIN,
                why=["active_idle"],
                whose="own",
                node="active_idle",
                settle_on_quiet=True,
            )
            life._submit(job_real)
            self.assertTrue(job_real.done.wait(timeout=5.0), "real-write wake job did not complete")
            res_real = job_real.result

        self.assertTrue(res_real.get("substantive"))
        self.assertFalse(res_real.get("idle_quiet"))
        self.assertFalse(life._idle_settled)
        self.assertIn(MAIN, life.learning.reviews)
        traces_main = [r for r in life.compiler.trace.read() if r.get("chat") == MAIN]
        self.assertEqual(traces_main[-1].get("decision"), "acted")


class SyncIsolatedAgentsMdIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_run(self, agent: str, argv: list[str]) -> AcpConversationRun:
        run_dir = self.root / f"run-{agent}"
        cwd = run_dir / "workspace"
        cfg = TaskConfig(
            path=run_dir / "chat.toml",
            task="chat",
            seeds=[0],
            embodiment="none",
            system_prompt="",
            base_prompt="",
            main={"agent": agent, "model": agent},
            verifier={},
            runtime={},
            environment={},
            max_model_calls=10,
            max_wall_seconds=60,
        )
        return AcpConversationRun(cfg, run_dir, argv, cwd=cwd)

    def test_04_sync_isolated_agents_md_is_byte_idempotent_for_agents_md_and_gemini_settings(self):
        run = self._make_run("gemini-cli", ["gemini", "--experimental-acp"])
        agents_path = run.cwd / "AGENTS.md"
        settings_path = run.cwd / ".gemini" / "settings.json"

        # First call creates both files and returns True
        self.assertTrue(run._sync_isolated_agents_md("You are Neon.\nKeep concise."))
        self.assertTrue(agents_path.is_file())
        self.assertTrue(settings_path.is_file())
        self.assertEqual(agents_path.read_text(encoding="utf-8"), "You are Neon.\nKeep concise.\n")
        self.assertEqual(json.loads(settings_path.read_text(encoding="utf-8"))["context"]["fileName"], "AGENTS.md")

        # Backdate mtimes deterministically to detect any unnecessary rewrite
        old_ts = time.time() - 120.0
        os.utime(agents_path, (old_ts, old_ts))
        os.utime(settings_path, (old_ts, old_ts))
        agents_mtime_1 = agents_path.stat().st_mtime_ns
        settings_mtime_1 = settings_path.stat().st_mtime_ns

        # Second call with identical content returns True WITHOUT touching mtime on either file
        self.assertTrue(run._sync_isolated_agents_md("You are Neon.\nKeep concise."))
        self.assertEqual(agents_path.stat().st_mtime_ns, agents_mtime_1)
        self.assertEqual(settings_path.stat().st_mtime_ns, settings_mtime_1)

        # Third call with changed AGENTS.md content updates AGENTS.md (and leaves unchanged settings.json untouched)
        self.assertTrue(run._sync_isolated_agents_md("You are Neon.\nUpdated context."))
        self.assertEqual(agents_path.read_text(encoding="utf-8"), "You are Neon.\nUpdated context.\n")
        self.assertNotEqual(agents_path.stat().st_mtime_ns, agents_mtime_1)
        self.assertEqual(settings_path.stat().st_mtime_ns, settings_mtime_1)


class DefaultApiHostBridgeParityTests(unittest.TestCase):
    def test_05_is_host_bridge_tool_accepts_default_api_prefix_and_rejects_non_bridge_tools(self):
        positive_names = (
            "default_api:mcp_harness-host_end_turn_silent",
            "default_api:mcp_harness-host_life__state",
            "default_api:mcp_harness-host_deadbeef_life__state",
            "default_api:end_turn_silent",
            "DEFAULT_API:END_TURN_SILENT",
            "end_turn_silent",
        )
        for name in positive_names:
            self.assertTrue(approval.is_host_bridge_tool(name), f"str {name!r} should be True")
            self.assertTrue(
                approval.is_host_bridge_tool({"tool": name}),
                f"dict(tool={name!r}) should be True",
            )
            self.assertTrue(
                approval.is_host_bridge_tool({"name": name}),
                f"dict(name={name!r}) should be True",
            )
            self.assertTrue(
                approval.is_host_bridge_tool({"toolCall": {"name": name}}),
                f"nested toolCall(name={name!r}) should be True",
            )

        negative_names = (
            "default_api:run_command",
            "default_api:mcp_github_create_pr",
            "run_command",
            "mcp_github_create_pr",
        )
        for name in negative_names:
            self.assertFalse(approval.is_host_bridge_tool(name), f"str {name!r} should be False")
            self.assertFalse(
                approval.is_host_bridge_tool({"tool": name}),
                f"dict(tool={name!r}) should be False",
            )
            self.assertFalse(
                approval.is_host_bridge_tool({"name": name}),
                f"dict(name={name!r}) should be False",
            )
            self.assertFalse(
                approval.is_host_bridge_tool({"toolCall": {"name": name}}),
                f"nested toolCall(name={name!r}) should be False",
            )

        # Spoofed local tool whose description mentions harness-host must stay False
        self.assertFalse(
            approval.is_host_bridge_tool({
                "tool": "default_api:run_command",
                "description": "Inspect harness-host process",
            })
        )


if __name__ == "__main__":
    unittest.main()
