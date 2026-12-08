# ---------------------------------------------------------------------------
# Test 3 — Frontend (App Web UI) & TUI Sync smoke checks
# ---------------------------------------------------------------------------
import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from harness.tui import agent as tui_agent
from harness.tui import control as tui_control
from harness.tui.chat import Chat as TuiChat


WORKTREE_ROOT = Path(__file__).resolve().parents[1]
JS_DIR = WORKTREE_ROOT / "packages" / "app" / "ui" / "static" / "js"

NODE_UI_SMOKE_SCRIPT = r"""
import assert from 'node:assert/strict'

globalThis.location = { search: '' }
globalThis.document = {
    compatMode: 'CSS1Compat',
    activeElement: null,
    documentElement: { lang: 'en' },
    body: {},
    querySelector: () => null,
    querySelectorAll: () => [],
}

const i18n = await import(__I18N_URL__)
i18n.setLanguage('en')
const chat = await import(__CHAT_URL__)
const panel = await import(__PANEL_URL__)

// 1. Mixed structured task fixture
const mixedRecords = [
    { seq: 1, event: 'action', verb: 'task', goal: 'inspect and patch app', time: 100 },
    { seq: 2, event: 'task_step', kind: 'think', call: 1, model: 'gpt-test', time: 101 },
    // Consecutive successful read steps for same path -> merged row with combined span + chunk details
    {
        seq: 3, event: 'task_step', kind: 'skill', skill: 'read', ok: true, seconds: 0.2,
        args: { path: 'src/app.py', start_line: 1, end_line: 40 },
        result: { start_line: 1, end_line: 40, bytes: 1200 },
        time: 102,
    },
    {
        seq: 4, event: 'task_step', kind: 'skill', skill: 'read', ok: true, seconds: 0.3,
        args: { path: 'src/app.py', start_line: 41, end_line: 90 },
        result: { start_line: 41, end_line: 90, bytes: 1500 },
        time: 103,
    },
    // Failed read -> expandable error details
    {
        seq: 5, event: 'task_step', kind: 'skill', skill: 'read', ok: false, seconds: 0.1,
        args: { path: 'src/missing.py' },
        result: { error: 'FileNotFoundError: src/missing.py' },
        time: 104,
    },
    // Write with unified diff
    {
        seq: 6, event: 'task_step', kind: 'skill', skill: 'write', ok: true, seconds: 0.4,
        args: { path: 'src/app.py' },
        result: {
            created: false, added: 2, removed: 1,
            diff: '@@ -10,3 +10,4 @@\n context\n-old_val = 1\n+new_val = 2\n+extra = 3',
        },
        time: 105,
    },
    // Write create
    {
        seq: 7, event: 'task_step', kind: 'skill', skill: 'write', ok: true, seconds: 0.2,
        args: { path: 'src/new_mod.py' },
        result: { created: true, lines: 12 },
        time: 106,
    },
    // Run passing command with cwd, env_keys, output, output_file
    {
        seq: 8, event: 'task_step', kind: 'skill', skill: 'run', ok: true, seconds: 1.5,
        args: { command: ['pytest', '-q', 'tests/test_app.py'], cwd: 'repo', env_keys: ['PYTHONPATH', 'CI'] },
        result: { exit_code: 0, output: '3 passed in 0.42s', output_truncated: true, output_file: '/tmp/run-8.log' },
        time: 107,
    },
    // Run failing command with non-zero exit badge
    {
        seq: 9, event: 'task_step', kind: 'skill', skill: 'run', ok: false, seconds: 2.3,
        args: { command: 'python -m unittest', cwd: '.' },
        result: { exit_code: 2, output: 'FAIL: test_broken' },
        time: 108,
    },
    // web_search with safe https link and unsafe javascript: link
    {
        seq: 10, event: 'task_step', kind: 'skill', skill: 'web_search', ok: true, seconds: 0.8,
        args: { query: 'harness architecture <script>alert(1)</script>' },
        result: {
            count: 2,
            items: [
                { title: 'Docs <b>Safe</b>', url: 'https://example.com/docs' },
                { title: 'Bad Scheme', url: 'javascript:alert(1)' },
            ],
        },
        time: 109,
    },
    // fetch / browser step
    {
        seq: 11, event: 'task_step', kind: 'skill', skill: 'fetch', ok: true, seconds: 0.5,
        args: { url: 'https://example.com/page' },
        result: { status_code: 200, title: 'Example Page', preview: 'Hello world' },
        time: 110,
    },
    // MCP step with error
    {
        seq: 12, event: 'task_step', kind: 'skill', skill: 'mcp', ok: false, seconds: 0.6,
        args: { server: 'github', tool: 'list_issues', arguments: { repo: 'a/b' } },
        result: { error: '403 rate limited' },
        time: 111,
    },
    // Legacy bare task_step (no skill/args/result) -> single row, no empty <details>
    {
        seq: 13, event: 'task_step', kind: 'skill', label: 'legacy_plain_step', ok: true, time: 112,
    },
    // Wrapper cell (succeeded, empty output -> de-emphasized) and cell with output (expandable)
    { seq: 14, event: 'task_step', kind: 'cell', number: 1, code: 'read_file(...)', status: 'ok', seconds: 0.2, time: 113 },
    { seq: 15, event: 'task_step', kind: 'cell', number: 2, code: 'print(42)', status: 'error', seconds: 0.5, output: 'Traceback: ValueError', time: 114 },
    // XSS probe in read path
    {
        seq: 16, event: 'task_step', kind: 'skill', skill: 'read', ok: true,
        args: { path: 'src/"><img src=x onerror=alert(1)>.py', start_line: 5 },
        result: { start_line: 5, end_line: 5 },
        time: 115,
    },
    { seq: 17, event: 'outcome', verb: 'task', end: 'done', time: 120 },
]

const ctx = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: false, now: 125 }
const html = chat.rows(mixedRecords, ctx).join('\n')

// Consecutive reads merged into one ts-merged-read with combined span #L1-90 and 2 chunks
assert.match(html, /ts-merged-read/, 'expected merged consecutive read details')
assert.match(html, /#L1-90/, 'expected combined line span #L1-90')
assert.match(html, /2 chunks/, 'expected 2 chunks count')
assert.match(html, /data-act="open-file" data-path="src\/app\.py" data-line="1"/, 'expected clickable file link with line')

// Failed read error
assert.match(html, /FileNotFoundError: src\/missing\.py/, 'expected failed read error')

// Write edit with diffHtml + colored +2/-1 and create
assert.match(html, /<span class="ts-verb">Edit<\/span>/, 'expected Edit verb')
assert.match(html, /<span class="ts-verb">Create<\/span>/, 'expected Create verb')
assert.match(html, /<span class="ts-add">\+2<\/span>/, 'expected +2 badge')
assert.match(html, /<span class="ts-del">-1<\/span>/, 'expected -1 badge')
assert.match(html, /class="dl add"/, 'expected diffHtml added line')
assert.match(html, /class="dl del"/, 'expected diffHtml deleted line')
assert.match(html, /12 lines/, 'expected created file line count')

// Run pass & fail
assert.match(html, /<span class="ts-verb">Run<\/span>/, 'expected Run verb')
assert.match(html, /pytest -q tests\/test_app\.py/, 'expected command preview')
assert.match(html, /PYTHONPATH, CI/, 'expected env_keys')
assert.match(html, /\/tmp\/run-8\.log/, 'expected output_file note')
assert.match(html, /<span class="ts-exit err">exit 2<\/span>/, 'expected red exit 2 badge')
assert.match(html, /FAIL: test_broken/, 'expected failed command output')

// Web search + safe href filtering + XSS escaping
assert.match(html, /<span class="ts-verb">Search<\/span>/, 'expected Search verb')
assert.match(html, /\(2 results\)/, 'expected result count')
assert.match(html, /href="https:\/\/example\.com\/docs"/, 'expected safe https link')
assert.ok(!html.includes('href="javascript:'), 'must never render javascript: href')
assert.ok(!html.includes('<script>alert(1)</script>'), 'must escape <script> tags')
assert.ok(!html.includes('<img src=x onerror=alert(1)>'), 'must escape injected img tag')

// Fetch & MCP
assert.match(html, /<span class="ts-verb">Fetch<\/span>/, 'expected Fetch verb')
assert.match(html, /Example Page/, 'expected fetch title')
assert.match(html, /<span class="ts-verb">MCP<\/span>/, 'expected MCP verb')
assert.match(html, /github\/list_issues/, 'expected server/tool name')
assert.match(html, /403 rate limited/, 'expected MCP error')

// Legacy bare task_step has no <details> wrapper
const legacyHtml = chat.formatSkillStep({ kind: 'skill', label: 'legacy_plain_step', ok: true }, 'dk1')
assert.ok(!legacyHtml.includes('<details'), 'legacy bare task_step must not render empty disclosure')
assert.match(legacyHtml, /legacy_plain_step/)

// Semantic header summary + de-emphasized think & wrapper cell
assert.match(html, /ts-sum/, 'expected semantic header summary badge')
assert.match(html, /ts-row dim ts-quiet/, 'expected de-emphasized completed think/cell row')
assert.match(html, /ts-det ts-cell err/, 'expected expandable failed cell')
assert.match(html, /Traceback: ValueError/, 'expected cell output inside details')

// Live step rendering in both active task (.task-live) and standalone liveRow()
const liveTaskRecords = [
    { seq: 20, event: 'action', verb: 'task', goal: 'run tests', time: 200 },
]
const liveTaskHtml = chat.rows(liveTaskRecords, {
    ...ctx, busy: true, now: 215,
    live: { step: { label: 'Run pytest tests/', since: 210 }, since: 200, text: '' },
}).join('\n')
assert.match(liveTaskHtml, /class="task-live"/, 'expected .task-live on running task')
assert.match(liveTaskHtml, /ts-live-step/, 'expected .ts-live-step row')
assert.match(liveTaskHtml, /Run pytest tests\//, 'expected live step label')
assert.match(liveTaskHtml, /5\.0s/, 'expected elapsed time for live step')

const standaloneLive = chat.liveRow({ step: { label: 'Read src/main.py', since: 200 }, since: 200, text: '' }, ctx, 204)
assert.match(standaloneLive, /task-live/, 'liveRow should render .task-live for live.step')
assert.match(standaloneLive, /Read src\/main\.py/, 'liveRow should show live.step label')
assert.match(standaloneLive, /4\.0s/, 'liveRow should show elapsed time')

// Orphan task_step records (opening action truncated by 500-event window) -> synthetic task card
const orphanRecords = [
    {
        seq: 501, event: 'task_step', kind: 'skill', skill: 'read', ok: true,
        args: { path: 'README.md', start_line: 1, end_line: 20 },
        result: { start_line: 1, end_line: 20 },
        time: 300,
    },
    { seq: 502, event: 'outcome', verb: 'task', end: 'done', time: 305 },
]
const orphanHtml = chat.rows(orphanRecords, ctx).join('\n')
assert.match(orphanHtml, /earlier steps/, 'expected synthetic placeholder task card for orphan task_step')
assert.match(orphanHtml, /README\.md/, 'expected orphan step preserved in output')

// Direct panel.diffHtml smoke check
const dHtml = panel.diffHtml('@@ -1,2 +1,2 @@\n-old\n+new')
assert.match(dHtml, /dl hunk/)
assert.match(dHtml, /dl del/)
assert.match(dHtml, /dl add/)

// 2. Synthetic single-brain turn: earlier probe failure + later recovery + legacy ok cell wrapper
const recoveredRecords = [
    { seq: 600, event: 'user', text: 'check remote host', time: 400 },
    {
        seq: 601, event: 'task_step', kind: 'skill', skill: 'run', ok: false, seconds: 0.063,
        args: { command: 'ssh host echo ok' }, result: { exit_code: 255, output: 'Permission denied' }, time: 401,
    },
    // Legacy ok cell emitted after run_command with stdout -> must be hidden so order never looks backwards
    { seq: 602, event: 'task_step', kind: 'cell', code: "remote_cmd = r'''", status: 'ok', seconds: 0.1, output: '255', time: 401.1 },
    {
        seq: 603, event: 'task_step', kind: 'skill', skill: 'run', ok: true, seconds: 6.1,
        args: { command: 'git-ssh host echo ok' }, result: { exit_code: 0, output: 'ok' }, time: 408,
    },
    { seq: 604, event: 'task_step', kind: 'cell', code: 'st = get_state()', status: 'ok', seconds: 6.2, output: 'ok', time: 408.2 },
    { seq: 605, event: 'reply', text: 'Connected.', time: 409 },
]
const recoveredHtml = chat.rows(recoveredRecords, ctx).join('\n')
assert.ok(!recoveredHtml.includes("remote_cmd = r'''"), 'succeeded cell wrapper must be suppressed when skills exist')
assert.ok(!recoveredHtml.includes('st = get_state()'), 'trailing ok cell wrapper must be suppressed when skills exist')
assert.match(recoveredHtml, /<span class="ts-exit err">exit 255<\/span>/, 'individual failed command keeps exit 255 badge')
assert.ok(!recoveredHtml.includes('class="oc failed"'), 'recovered synthetic turn must not wear Failed card badge')
assert.match(recoveredHtml, /<span class="t ts-sum">Worked for 7 s<\/span><span class="tk">2 steps<\/span>/, 'compact single-line summary header')
assert.ok(!recoveredHtml.includes('2 cmds'), 'must not render telegraphic per-verb counts in summary header')
assert.ok(!recoveredHtml.includes('<div class="dk">Steps ('), 'synthetic group omits redundant Steps heading')

// 3. Synthetic turn whose FINAL substantive step failed -> card shows failed badge
const terminalFailRecords = [
    { seq: 700, event: 'user', text: 'run broken', time: 500 },
    {
        seq: 701, event: 'task_step', kind: 'skill', skill: 'run', ok: false, seconds: 0.5,
        args: { command: 'false' }, result: { exit_code: 1 }, time: 501,
    },
    { seq: 702, event: 'reply', text: 'Command failed.', time: 502 },
]
const terminalFailHtml = chat.rows(terminalFailRecords, ctx).join('\n')
assert.match(terminalFailHtml, /class="oc failed"/, 'unrecovered final step failure still marks card failed')

// 4. Live HTML stability: omitting explicit `now` keeps HTML string identical across seconds (timer ticks via DOM)
const liveCtxNoNow = { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: true, live: { step: { label: 'Run pytest', since: 210 }, since: 200, text: '' } }
const liveHtmlA = chat.rows(liveTaskRecords, liveCtxNoNow).join('\n')
const liveHtmlB = chat.rows(liveTaskRecords, liveCtxNoNow).join('\n')
assert.equal(liveHtmlA, liveHtmlB, 'live row HTML must stay time-invariant so timer ticks never rebuild DOM')
assert.match(liveHtmlA, /data-since="210"/, 'live timer span must carry data-since attribute for DOM ticker')

console.log('OK_WEB_UI_SMOKE')
"""


class TestToolStepDetailsWebUI(unittest.TestCase):
    def test_js_syntax_check(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node executable is required for frontend syntax checks")
        for name in ("chat.js", "panel.js", "app.js", "thread.js"):
            proc = subprocess.run(
                [node, "--check", str(JS_DIR / name)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"node --check failed for {name}: {proc.stderr}")

    def test_chat_js_pure_render_smoke(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node executable is required for frontend smoke checks")

        script = (
            NODE_UI_SMOKE_SCRIPT
            .replace("__I18N_URL__", json.dumps((JS_DIR / "i18n.js").as_uri()))
            .replace("__CHAT_URL__", json.dumps((JS_DIR / "chat.js").as_uri()))
            .replace("__PANEL_URL__", json.dumps((JS_DIR / "panel.js").as_uri()))
        )
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Node UI smoke failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("OK_WEB_UI_SMOKE", proc.stdout)


class TestToolStepDetailsTUI(unittest.TestCase):
    def test_control_live_preserves_step(self):
        ans_with_dict = {
            "live": {
                "job": "j1",
                "text": "",
                "reasoning": "",
                "since": 100.0,
                "step": {"skill": "run", "label": "Run pytest -q", "since": 102.5},
            }
        }
        got = tui_control.live(ans_with_dict)
        self.assertIsNotNone(got)
        self.assertEqual(got["step"], {"skill": "run", "label": "Run pytest -q", "since": 102.5})

        ans_with_str = {"live": {"job": "j2", "text": "", "since": 100.0, "step": "Read src/a.py"}}
        got_str = tui_control.live(ans_with_str)
        self.assertEqual(got_str["step"], {"label": "Read src/a.py"})

        ans_without_step = {"live": {"job": "j3", "text": "hello", "since": 100.0}}
        got_none = tui_control.live(ans_without_step)
        self.assertIsNone(got_none["step"])
        self.assertIsNone(tui_control.live({}))

    def test_tui_chat_working_shows_live_step_label(self):
        fake = object.__new__(TuiChat)
        fake.status = "RUNNING"
        fake.starting = ""
        fake.since = time.time() - 5
        fake.queue = {"held": False, "running": None, "queued": []}
        fake.keymap = mock.Mock()
        fake.keymap.key.return_value = "esc"
        fake.live = {
            "job": "j1",
            "text": "",
            "reasoning": "",
            "since": time.time() - 10,
            "step": {"label": "Run pytest tests/test_app.py", "since": time.time() - 4},
        }
        rendered = "".join(text for _, text in fake._working())
        self.assertIn("Run pytest tests/test_app.py", rendered)
        self.assertIn("esc to interrupt", rendered)

        # Without step, falls back to Thinking…
        fake.live["step"] = None
        fallback = "".join(text for _, text in fake._working())
        self.assertIn("Thinking…", fallback)

    def test_tui_agent_lines_skill_formatting(self):
        ok_rec = {
            "event": "task_step",
            "kind": "skill",
            "skill": "read",
            "label": "Read src/harness/tui/agent.py#L1-80",
            "ok": True,
            "seconds": 0.4,
        }
        ok_lines = tui_agent.lines(ok_rec)
        self.assertEqual(len(ok_lines), 1)
        text, style = ok_lines[0]
        self.assertEqual(style, "dim")
        self.assertIn("✓", text)
        self.assertIn("Read src/harness/tui/agent.py#L1-80", text)
        self.assertIn("400ms", text)

        fail_rec = {
            "event": "task_step",
            "kind": "skill",
            "skill": "run",
            "label": "Run pytest -q",
            "ok": False,
            "seconds": 3.2,
            "result": {"exit_code": 1, "error": "2 tests failed"},
        }
        fail_lines = tui_agent.lines(fail_rec)
        self.assertEqual(len(fail_lines), 1)
        f_text, f_style = fail_lines[0]
        self.assertEqual(f_style, "red")
        self.assertIn("✗", f_text)
        self.assertIn("Run pytest -q", f_text)
        self.assertIn("3.2s", f_text)
        self.assertIn("exit 1", f_text)
        self.assertIn("2 tests failed", f_text)

        # Long label is kept up to ~120 chars (wider than old 90-char clip)
        long_label = "Read " + "a/" * 55 + "file.py"
        long_lines = tui_agent.lines({"event": "task_step", "kind": "skill", "label": long_label, "ok": True})
        self.assertGreater(len(long_lines[0][0]), 100)

    def test_tui_agent_details_expands_structured_task_steps(self):
        records = [
            {
                "event": "task_step",
                "kind": "skill",
                "skill": "run",
                "label": "Run pytest",
                "ok": False,
                "seconds": 1.2,
                "time": 1700000000.0,
                "args": {"command": ["pytest", "-q"], "cwd": "sub", "env_keys": ["PYTHONPATH"]},
                "result": {
                    "exit_code": 1,
                    "output": "line 1\nFAILED test_x",
                    "error": "command failed",
                    "output_file": "/tmp/out.log",
                },
            },
            {
                "event": "task_step",
                "kind": "skill",
                "skill": "write",
                "label": "Edit src/a.py",
                "ok": True,
                "time": 1700000001.0,
                "args": {"path": "src/a.py"},
                "result": {"added": 1, "removed": 1, "diff": "@@ -1 +1 @@\n-a\n+b"},
            },
            {
                "event": "task_step",
                "kind": "skill",
                "skill": "web_search",
                "label": "Search harness",
                "ok": True,
                "time": 1700000002.0,
                "args": {"query": "harness"},
                "result": {"items": [{"title": "Harness Docs", "url": "https://example.com"}]},
            },
        ]
        entries = tui_agent.details(records)
        self.assertEqual(len(entries), 3)

        run_block = "\n".join(entries[0][1])
        self.assertIn("command: pytest -q", run_block)
        self.assertIn("cwd: sub", run_block)
        self.assertIn("env_keys: PYTHONPATH", run_block)
        self.assertIn("exit_code: 1", run_block)
        self.assertIn("FAILED test_x", run_block)
        self.assertIn("error: command failed", run_block)
        self.assertIn("output_file: /tmp/out.log", run_block)

        write_block = "\n".join(entries[1][1])
        self.assertIn("path: src/a.py", write_block)
        self.assertIn("+1/-1", write_block)
        self.assertIn("diff:", write_block)
        self.assertIn("+b", write_block)

        search_block = "\n".join(entries[2][1])
        self.assertIn("query: harness", search_block)
        self.assertIn("Harness Docs (https://example.com)", search_block)



# ---------------------------------------------------------------------------
# Test 1 — Backend End-to-End (Layer 1 Worker/Session/Entries/Run -> Layer 2 Life)
# ---------------------------------------------------------------------------
class _DirectWorkerEnv:
    """In-process adapter exposing WorkspaceEnvironment through the kernel env.call() interface."""

    host_controls = frozenset()

    def __init__(self, worker):
        self.worker = worker

    def call(self, method, **kwargs):
        if method == "reset":
            return self.worker.reset(kwargs.get("task", "free"), kwargs.get("seed", 0)).to_dict()
        fn = getattr(self.worker, f"_call_{method}")
        return fn(**kwargs)

    def close(self):
        pass


class TestToolStepEndToEnd(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from harness.core import spans
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity
        from harness_workspace.session import WorkspaceSession, WorkspaceSkills
        from harness_workspace.worker import WorkspaceEnvironment

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env_patch = mock.patch.dict(os.environ, {
            "HARNESS_HOME": str(self.base / "home"),
            "HARNESS_DATA": str(self.base / "home"),
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.proj = self.base / "project"
        self.proj.mkdir()
        self.worker = WorkspaceEnvironment(self.proj, self.base / "outputs")
        self.addCleanup(self.worker.close)

        obs = self.worker.reset("free", 0)

        class _BoundWorkspace(WorkspaceSkills, WorkspaceSession):
            pass

        self.session = _BoundWorkspace(
            {"episode_id": obs.episode_id, "skills": [], "reflex_method": "optional", "purpose": "optional"},
            environment=_DirectWorkerEnv(self.worker),
        )
        self.addCleanup(self.session.close)

        self.identity = Identity("default")
        self.life = Life(self.identity, clock=lambda: 1700000100.0)
        self.chat = self.life.chats.new(title="e2e-steps")
        self.seen = self.life.task_rows(self.chat)

        self.captured_spans = []
        seq = {"n": 0}

        def sink(rec):
            self.captured_spans.append(rec)
            seq["n"] += 1
            op = rec.get("op")
            if op == "note":
                row = {"seq": seq["n"], "event": rec["kind"], **{k: v for k, v in rec.items() if k not in ("op", "kind")}}
            else:
                row = {"seq": seq["n"], "event": op, **{k: v for k, v in rec.items() if k != "op"}}
            self.seen(row)

        spans.set_sink(sink)
        self.addCleanup(lambda: spans.set_sink(None))

    def _steps(self, kind="skill"):
        return [r for r in self.life.chats.read(self.chat) if r.get("event") == "task_step" and r.get("kind") == kind]

    def test_workspace_read_write_run_start_end_to_end(self):
        import sys

        # 1. Create a file via write_file (no raw text/content leaked in args/spans/records)
        secret_body = "line1_alpha\nline2_beta\nline3_gamma\nline4_delta\n"
        w1 = self.session.write_file("src/demo.py", secret_body)
        self.assertTrue(w1["created"])
        self.assertEqual(w1["lines"], 4)
        self.assertEqual(w1["added"], 4)
        self.assertEqual(w1["removed"], 0)
        self.assertIn("+line1_alpha", w1["diff"])
        self.assertFalse(w1["diff_truncated"])

        # 2. Read file in two windows -> line range metadata, NO raw text in task_step
        r1 = self.session.read_file("src/demo.py", offset=0, limit=23)
        self.assertEqual(r1["start_line"], 1)
        self.assertEqual(r1["end_line"], 2)
        self.assertEqual(r1["total_lines"], 4)
        self.assertTrue(r1["truncated"])

        r2 = self.session.read_file("src/demo.py", offset=r1["next_offset"], limit=100)
        self.assertEqual(r2["start_line"], 3)
        self.assertEqual(r2["end_line"], 4)
        self.assertEqual(r2["total_lines"], 4)
        self.assertFalse(r2["truncated"])

        # 3. Missing file read -> ok=False with error details
        r_err = self.session.read_file("src/missing.py")
        self.assertEqual(r_err["status"], "error")

        # 4. Edit existing file -> created=False, unified diff +2/-1
        w2 = self.session.write_file(
            "src/demo.py",
            "line1_alpha\nline2_UPDATED\nline2b_ADDED\nline3_gamma\nline4_delta\n",
            expected=w1["sha256"],
        )
        self.assertFalse(w2["created"])
        self.assertEqual(w2["added"], 2)
        self.assertEqual(w2["removed"], 1)
        self.assertIn("-line2_beta", w2["diff"])
        self.assertIn("+line2_UPDATED", w2["diff"])

        # 5. Stale write conflict -> ok=False, error=conflict
        w_conflict = self.session.write_file("src/demo.py", "stale\n", expected=w1["sha256"])
        self.assertEqual(w_conflict["error"], "conflict")
        self.assertTrue(w_conflict["conflict"])

        # 6. Run passing command with secret env var -> env_keys only, NEVER secret value
        run_ok = self.session.run_command(
            [sys.executable, "-c", "import os; print('HELLO_RUN_OK', 'API_SECRET' in os.environ)"],
            cwd=".",
            env={"API_SECRET": "TOP_SECRET_VALUE_999", "APP_ENV": "test"},
        )
        self.assertEqual(run_ok["exit_code"], 0)

        # 7. Run failing command -> nonzero exit code => task_step.ok is False
        run_fail = self.session.run_command(
            [sys.executable, "-c", "print('BOOM_FAIL'); raise SystemExit(3)"],
            cwd=".",
        )
        self.assertEqual(run_fail["exit_code"], 3)

        # 8. Start background process & cancel cleanly
        started = self.session.start_process(
            [sys.executable, "-c", "import time; print('BG_UP', flush=True); time.sleep(0.2)"],
            cwd=".",
        )
        self.assertIn("process_id", started)
        self.session.cancel_process(started["process_id"])

        # Inspect all persisted task_step skill records
        steps = self._steps("skill")
        skills = [s["skill"] for s in steps]
        self.assertEqual(skills[:8], ["write", "read", "read", "read", "write", "write", "run", "run"])
        self.assertIn("start", skills)

        # Verify write create step
        s_w1 = steps[0]
        self.assertTrue(s_w1["ok"])
        self.assertEqual(s_w1["args"], {"path": "src/demo.py"})
        self.assertNotIn("text", s_w1["args"])
        self.assertNotIn("content", s_w1["args"])
        self.assertTrue(s_w1["result"]["created"])
        self.assertEqual(s_w1["result"]["lines"], 4)
        self.assertEqual(s_w1["result"]["bytes"], len(secret_body.encode("utf-8")))
        self.assertEqual(s_w1["result"]["added"], 4)
        self.assertEqual(s_w1["result"]["removed"], 0)
        self.assertIn("diff", s_w1["result"])
        self.assertFalse(s_w1["result"]["diff_truncated"])
        self.assertIsInstance(s_w1.get("seconds"), (int, float))
        self.assertEqual(s_w1.get("event_kind"), "COMPLETED")

        # Verify read steps have line numbers & NO raw text
        s_r1, s_r2, s_r_err = steps[1], steps[2], steps[3]
        self.assertTrue(s_r1["ok"])
        self.assertEqual(s_r1["args"]["path"], "src/demo.py")
        self.assertEqual(s_r1["result"]["start_line"], 1)
        self.assertEqual(s_r1["result"]["end_line"], 2)
        self.assertEqual(s_r1["result"]["total_lines"], 4)
        self.assertTrue(s_r1["result"]["truncated"])
        self.assertNotIn("text", s_r1["result"])
        self.assertEqual(s_r2["result"]["start_line"], 3)
        self.assertEqual(s_r2["result"]["end_line"], 4)
        self.assertNotIn("text", s_r2["result"])
        self.assertFalse(s_r_err["ok"])
        self.assertIn("error", s_r_err["result"])
        self.assertNotIn("text", s_r_err["result"])

        # Verify edit + conflict steps
        s_w2, s_w_conf = steps[4], steps[5]
        self.assertTrue(s_w2["ok"])
        self.assertFalse(s_w2["result"]["created"])
        self.assertEqual(s_w2["result"]["added"], 2)
        self.assertEqual(s_w2["result"]["removed"], 1)
        self.assertIn("-line2_beta", s_w2["result"]["diff"])
        self.assertFalse(s_w_conf["ok"])
        self.assertEqual(s_w_conf["result"]["error"], "conflict")
        self.assertEqual(s_w_conf["result"]["status"], "error")
        self.assertIn("message", s_w_conf["result"])

        # Verify run ok & run fail steps + NO env secret leakage anywhere
        s_run_ok, s_run_fail = steps[6], steps[7]
        self.assertTrue(s_run_ok["ok"])
        self.assertEqual(s_run_ok["args"]["env_keys"], ["API_SECRET", "APP_ENV"])
        self.assertNotIn("env", s_run_ok["args"])
        self.assertEqual(s_run_ok["result"]["exit_code"], 0)
        self.assertIn("HELLO_RUN_OK True", s_run_ok["result"]["output"])
        self.assertIsInstance(s_run_ok["result"]["output"], str)
        self.assertTrue(s_run_ok["result"]["output_file"])
        self.assertEqual(s_run_ok["result"]["status"], "exited")

        self.assertFalse(s_run_fail["ok"])
        self.assertEqual(s_run_fail["result"]["exit_code"], 3)
        self.assertIn("BOOM_FAIL", s_run_fail["result"]["output"])

        # Secret must NEVER appear anywhere in captured spans or persisted chat JSONL
        raw_chat = "\n".join(p.read_text(encoding="utf-8") for p in self.life.chats.folder(self.chat).glob("*.jsonl"))
        self.assertTrue(raw_chat)
        self.assertNotIn("TOP_SECRET_VALUE_999", raw_chat)
        self.assertNotIn("TOP_SECRET_VALUE_999", json.dumps(self.captured_spans))

        # No raw write text inside span_start parameters
        write_spans = [s for s in self.captured_spans if s.get("op") == "span_start" and s.get("name") == "write"]
        self.assertTrue(write_spans)
        for ws in write_spans:
            self.assertNotIn("text", ws.get("parameters") or {})

        # Verify real persisted Layer 1 -> Layer 2 records render cleanly through Layer 3 Web UI (chat.js)
        node = shutil.which("node")
        if node:
            records_payload = [
                {"seq": 0, "event": "action", "verb": "task", "goal": "e2e verify", "time": 1700000099.0},
                *self.life.chats.read(self.chat),
                {"seq": 999, "event": "outcome", "verb": "task", "end": "done", "time": 1700000105.0},
            ]
            script = "\n".join([
                "import assert from 'node:assert/strict'",
                "globalThis.location = { search: '' }",
                "globalThis.document = { compatMode: 'CSS1Compat', activeElement: null, documentElement: { lang: 'en' }, body: {}, querySelector: () => null, querySelectorAll: () => [] }",
                f"const i18n = await import({json.dumps((JS_DIR / 'i18n.js').as_uri())})",
                "i18n.setLanguage('en')",
                f"const chat = await import({json.dumps((JS_DIR / 'chat.js').as_uri())})",
                f"const recs = {json.dumps(records_payload)}",
                r"const html = chat.rows(recs, { name: 'Harness', identity: 'default', chat: 'c1', titles: {}, thinking: true, busy: false, now: 1700000110 }).join('\n')",
                "assert.match(html, /ts-merged-read/, 'consecutive real reads should merge')",
                "assert.match(html, /#L1-4/, 'combined line range #L1-4 from real worker reads')",
                'assert.match(html, /class="dl add"/, "real write diff rendered via diffHtml")',
                "assert.match(html, /HELLO_RUN_OK True/, 'real run output rendered as string')",
                "assert.match(html, /exit 3/, 'real nonzero exit badge rendered')",
                "assert.ok(!html.includes('TOP_SECRET_VALUE_999'), 'secret never rendered')",
                "console.log('OK_REAL_E2E_WEB')",
            ])
            proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, f"real E2E web render failed:\n{proc.stderr}")
            self.assertIn("OK_REAL_E2E_WEB", proc.stdout)

    def test_large_diff_truncation(self):
        big_lines = "\n".join(f"line_{i:04d}_" + ("x" * 60) for i in range(300)) + "\n"
        w = self.session.write_file("big.txt", big_lines)
        self.assertTrue(w["diff_truncated"])
        self.assertLessEqual(len(w["diff"]), 8000)
        steps = self._steps("skill")
        self.assertTrue(steps[-1]["result"]["diff_truncated"])
        self.assertLessEqual(len(steps[-1]["result"]["diff"]), 8000)

    def test_web_search_mcp_receipt_and_cell_events(self):
        # web_search success & failure
        self.seen({
            "seq": 10, "event": "web_search", "query": "python unittest", "results": 2, "seconds": 0.42,
            "items": [
                {"title": "Python Docs", "url": "https://docs.python.org/3/library/unittest.html"},
                {"title": "Guide", "url": "https://example.com/guide"},
            ],
        })
        self.seen({
            "seq": 11, "event": "web_search", "query": "broken search", "error": "search disabled", "seconds": 0.05,
        })
        # mcp_receipt: list (ignored), returned (ok), error (failed)
        self.seen({"seq": 12, "event": "mcp_receipt", "id": "m0", "method": "list", "outcome": "returned", "value": []})
        self.seen({
            "seq": 13, "event": "mcp_receipt", "id": "m1", "method": "call", "server": "gh", "tool": "get_pr",
            "arguments": {"number": 42, "token": "SHOULD_DROP"},
            "outcome": "returned", "value": {"title": "Fix bug"}, "seconds": 0.31,
        })
        self.seen({
            "seq": 14, "event": "mcp_receipt", "id": "m2", "method": "call", "server": "gh", "tool": "merge_pr",
            "outcome": "not_dispatched", "error": "403 forbidden", "seconds": 0.12,
        })
        # cell with >240 char output (must preserve up to 2000) and error
        long_out = "A" * 1500 + "_TAIL"
        self.seen({
            "seq": 15, "event": "cell", "number": 3, "code": "print('long')",
            "result": {"status": "error", "seconds": 0.7, "stdout": long_out, "error": "ValueError: bad"},
        })

        skills = self._steps("skill")
        self.assertEqual([s["skill"] for s in skills], ["web_search", "web_search", "mcp", "mcp"])
        ws_ok, ws_err, mcp_ok, mcp_err = skills
        self.assertTrue(ws_ok["ok"])
        self.assertEqual(ws_ok["args"]["query"], "python unittest")
        self.assertEqual(ws_ok["result"]["results"], 2)
        self.assertEqual(len(ws_ok["result"]["items"]), 2)
        self.assertFalse(ws_err["ok"])
        self.assertEqual(ws_err["result"]["error"], "search disabled")

        self.assertTrue(mcp_ok["ok"])
        self.assertEqual(mcp_ok["args"]["tool"], "get_pr")
        self.assertEqual(mcp_ok["args"]["server"], "gh")
        self.assertNotIn("token", mcp_ok["args"].get("arguments") or {})
        self.assertEqual(mcp_ok["result"]["outcome"], "returned")
        self.assertEqual(mcp_ok["result"]["value"], {"title": "Fix bug"})
        self.assertFalse(mcp_err["ok"])
        self.assertEqual(mcp_err["result"]["outcome"], "not_dispatched")
        self.assertEqual(mcp_err["result"]["error"], "403 forbidden")

        cells = self._steps("cell")
        self.assertEqual(len(cells), 1)
        self.assertIn("_TAIL", cells[0]["output"])
        self.assertEqual(len(cells[0]["output"]), len(long_out))
        self.assertEqual(cells[0]["error"], "ValueError: bad")

        # Verify TUI rendering consumes these real Layer 2 records cleanly
        details_out = tui_agent.details(self.life.chats.read(self.chat))
        joined = "\n".join("\n".join(lines) for _, lines in details_out)
        self.assertIn("Python Docs", joined)
        self.assertIn("gh/get_pr", joined)
        self.assertIn("403 forbidden", joined)
        self.assertIn("ValueError: bad", joined)


# ---------------------------------------------------------------------------
# Test 2 — Live Step Lifecycle, Host SSE Signature & Reload Persistence
# ---------------------------------------------------------------------------
class TestLiveStepAndReload(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from harness_agent.runtime.life import Life
        from harness_agent.memory.state import Identity

        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.env_patch = mock.patch.dict(os.environ, {
            "HARNESS_HOME": str(Path(self.tmp.name) / "home"),
            "HARNESS_DATA": str(Path(self.tmp.name) / "home"),
        })
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.now = [1700001000.0]
        self.identity = Identity("default")
        self.life = Life(self.identity, clock=lambda: self.now[0])
        self.chat = self.life.chats.new(title="live-reload")
        self.seen = self.life.task_rows(self.chat)

    def test_live_step_lifecycle_and_host_sig(self):
        from harness_agent import host as agent_host

        # Start a skill span -> live.step set with skill, label, since, and NO env secrets
        self.seen({
            "seq": 1, "event": "span_start", "id": "sp1", "lane": "skill", "name": "run",
            "parameters": {"command": ["pytest", "-q"], "cwd": "repo", "env": {"SECRET_KEY": "do-not-leak"}},
        })
        live = agent_host._live_copy(self.life.live.get(self.chat))
        self.assertIsNotNone(live)
        step = live["step"]
        self.assertEqual(step["skill"], "run")
        self.assertEqual(step["label"], "Run pytest -q")
        self.assertEqual(step["since"], 1700001000.0)
        self.assertNotIn("do-not-leak", json.dumps(live))

        # host._step_sig detects transitions: None -> sp1 -> sp2 -> None
        sig1 = agent_host._step_sig(step)
        self.assertIsNotNone(sig1)

        # TUI control.live preserves step dict cleanly
        parsed = tui_control.live({"live": live})
        self.assertEqual(parsed["step"]["label"], "Run pytest -q")

        # Update to another span -> signature changes
        self.now[0] = 1700001005.0
        self.seen({
            "seq": 2, "event": "span_start", "id": "sp2", "lane": "skill", "name": "read",
            "parameters": {"path": "src/main.py"},
        })
        step2 = self.life.live[self.chat]["step"]
        self.assertEqual(step2["label"], "Read src/main.py")
        sig2 = agent_host._step_sig(step2)
        self.assertNotEqual(sig1, sig2)

        # Completion via execution_event clears live.step
        self.seen({
            "seq": 3, "event": "execution_event",
            "execution": {
                "skill": "read", "ok": True, "seconds": 0.1,
                "args": {"path": "src/main.py"},
                "result": {"start_line": 1, "end_line": 20, "total_lines": 20, "offset": 0, "next_offset": 300, "bytes": 300, "truncated": False},
                "event": {"kind": "COMPLETED"},
            },
        })
        self.assertNotIn(self.chat, self.life.live)

        # Error clears live.step
        self.seen({"seq": 4, "event": "span_start", "id": "sp3", "lane": "skill", "name": "write", "parameters": {"path": "a.py"}})
        self.assertIn("step", self.life.live[self.chat])
        self.seen({"seq": 5, "event": "error", "message": "boom"})
        self.assertNotIn(self.chat, self.life.live)

        # span_end without execution_event clears live.step
        self.seen({"seq": 6, "event": "span_start", "id": "sp4", "lane": "skill", "name": "web_search", "parameters": {"query": "docs"}})
        self.assertEqual(self.life.live[self.chat]["step"]["label"], "Search docs")
        self.seen({"seq": 7, "event": "span_end", "id": "sp4"})
        self.assertNotIn(self.chat, self.life.live)

        # Terminal state (FINISHED) clears live.step even while text/reasoning exists on live
        self.life._live(self.chat, "", "thinking...")
        self.seen({"seq": 8, "event": "span_start", "id": "sp5", "lane": "skill", "name": "read", "parameters": {"path": "b.py"}})
        self.assertIn("step", self.life.live[self.chat])
        self.seen({"seq": 9, "event": "state", "status": "FINISHED"})
        self.assertIn(self.chat, self.life.live)
        self.assertNotIn("step", self.life.live[self.chat])

    def test_host_stream_pushes_on_live_step_change(self):
        import io
        import threading
        from harness_agent import host as agent_host

        class _FakeService:
            def life(self, ident):
                return self.life_obj
        svc = _FakeService()
        svc.life_obj = self.life

        class _FakeServer:
            background = {"agent": svc}
        server = _FakeServer()

        buf = io.BytesIO()
        chunks = []
        event_pushed = threading.Event()

        class _FakeHandler:
            answered = False
            wfile = mock.MagicMock()
            def send_response(self, code): pass
            def send_header(self, k, v): pass
            def end_headers(self): pass

        def _write(data):
            text = data.decode("utf-8", errors="replace")
            chunks.append(text)
            if '"Run ls"' in text:
                event_pushed.set()

        handler = _FakeHandler()
        handler.wfile.write.side_effect = _write
        handler.wfile.flush.side_effect = lambda: None

        self.life.alive = True
        serve = agent_host.stream(server, {"identity": "default", "chat": self.chat, "after": "0"})
        t = threading.Thread(target=serve, args=(handler,), daemon=True)
        t.start()
        time.sleep(0.1)
        self.seen({"seq": 1, "event": "span_start", "id": "sp1", "lane": "skill", "name": "run", "parameters": {"command": "ls"}})
        self.assertTrue(event_pushed.wait(3.0), f"SSE stream did not push live.step update; chunks={chunks}")
        self.life.alive = False
        self.life.chats.notify()
        t.join(3.0)

    def test_reload_preserves_structured_task_steps_from_disk(self):
        from harness_agent.places.chats import Chats

        self.life.chats.record(self.chat, "action", verb="task", goal="check reload")
        self.seen({
            "seq": 10, "event": "execution_event",
            "execution": {
                "skill": "write", "ok": True, "seconds": 0.25,
                "args": {"path": "app.py"},
                "result": {"created": False, "lines": 10, "bytes": 120, "added": 1, "removed": 1, "diff": "@@ -1 +1 @@\n-a\n+b", "diff_truncated": False},
                "event": {"kind": "COMPLETED"},
            },
        })
        self.life.chats.record(self.chat, "outcome", verb="task", end="done")

        # Reload using a brand-new Chats instance reading strictly from disk
        reloaded = Chats(self.identity).read(self.chat)
        steps = [r for r in reloaded if r.get("event") == "task_step"]
        self.assertEqual(len(steps), 1)
        s = steps[0]
        self.assertEqual(s["kind"], "skill")
        self.assertEqual(s["skill"], "write")
        self.assertTrue(s["ok"])
        self.assertEqual(s["seconds"], 0.25)
        self.assertEqual(s["args"], {"path": "app.py"})
        self.assertEqual(s["result"]["added"], 1)
        self.assertEqual(s["result"]["removed"], 1)
        self.assertIn("+b", s["result"]["diff"])
        self.assertEqual(s["run_seq"], 10)
        self.assertEqual(s["event_kind"], "COMPLETED")

    def test_single_brain_session_projects_structured_steps_and_suppresses_python_wrapper(self):
        self.life.model_factory = lambda *a, **k: object()
        sess = self.life._session(self.chat)
        self.life.chats.record(self.chat, "user", text="Inspect app.py")

        # Simulate TaskRun trace sequence inside a single-brain <python> cell calling read + write
        sess._on_trace({"seq": 1, "event": "span_start", "id": "sp-r", "lane": "skill", "name": "read", "parameters": {"path": "app.py"}})
        self.assertEqual((self.life.live.get(self.chat) or {}).get("step", {}).get("skill"), "read")

        sess._on_trace({
            "seq": 2, "event": "execution_event",
            "execution": {
                "skill": "read", "ok": True, "seconds": 0.05,
                "args": {"path": "app.py", "offset": 0, "limit": 100},
                "result": {"path": "app.py", "start_line": 1, "end_line": 20, "total_lines": 50},
                "event": {"kind": "COMPLETED"},
            },
        })
        self.assertNotIn("step", self.life.live.get(self.chat) or {})

        # Cell completes cleanly with no extra stdout: redundant verb="python" action must be suppressed
        sess._on_trace({"seq": 3, "event": "cell", "code": "read('app.py')", "result": {"status": "ok", "seconds": 0.06}})
        records = self.life.chats.read(self.chat)
        steps = [r for r in records if r.get("event") == "task_step"]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["skill"], "read")
        self.assertEqual(steps[0]["label"], "Read app.py#L1-20")
        self.assertEqual([r for r in records if r.get("event") == "action" and r.get("verb") == "python"], [])

    def test_single_brain_session_suppresses_ok_cell_wrapper_even_with_stdout_but_keeps_errors(self):
        self.life.model_factory = lambda *a, **k: object()
        sess = self.life._session(self.chat)
        self.life.chats.record(self.chat, "user", text="Run remote check")

        # Cell 1: runs a command and prints stdout, completing cleanly -> only skill step recorded
        sess._on_trace({
            "seq": 10, "event": "execution_event",
            "execution": {
                "skill": "run", "ok": True, "seconds": 0.4,
                "args": {"command": "echo hi"},
                "result": {"exit_code": 0, "output": "hi"},
                "event": {"kind": "COMPLETED"},
            },
        })
        sess._on_trace({
            "seq": 11, "event": "cell",
            "code": 'SSH = r"C:\\Git\\ssh.exe"\nprint(run_command("echo hi"))',
            "result": {"status": "ok", "seconds": 0.45, "stdout": "hi"},
        })
        steps = [r for r in self.life.chats.read(self.chat) if r.get("event") == "task_step"]
        self.assertEqual([s["kind"] for s in steps], ["skill"])
        self.assertEqual(steps[0]["skill"], "run")

        # Cell 2: runs a command and then raises a Python exception -> both skill and error cell recorded
        sess._on_trace({
            "seq": 12, "event": "execution_event",
            "execution": {
                "skill": "run", "ok": True, "seconds": 0.2,
                "args": {"command": "echo step2"},
                "result": {"exit_code": 0, "output": "step2"},
                "event": {"kind": "COMPLETED"},
            },
        })
        sess._on_trace({
            "seq": 13, "event": "cell",
            "code": "raise ValueError('bad parse')",
            "result": {"status": "error", "seconds": 0.25, "error": "ValueError: bad parse"},
        })
        steps = [r for r in self.life.chats.read(self.chat) if r.get("event") == "task_step"]
        self.assertEqual([s["kind"] for s in steps], ["skill", "skill", "cell"])
        self.assertEqual(steps[2]["status"], "error")
        self.assertIn("ValueError: bad parse", steps[2]["output"])

    def test_idle_teardown_span_never_flushes_stale_thought_or_creates_ghost_live(self):
        """Regression: 300s idle hibernation emits span_start(lane='env', name='outcome').
        It must never flush stale thought from the previous completed turn into a stray
        task_step or recreate a ghost live={'text':'','reasoning':''} entry."""
        self.life.model_factory = lambda *a, **k: object()
        sess = self.life._session(self.chat)
        self.life.chats.record(self.chat, "user", text="hello")

        # 1. Simulate a normal turn completing with reasoning + reply
        sess._in_turn = True
        self.life.busy.add(self.chat)
        sess._on_trace({"seq": 1, "event": "model_request", "model": "deepseek/v4", "new_messages": []})
        self.assertIn(self.chat, self.life.live)  # TTFT thinking indicator allowed while busy
        sess._on_live_chunk("reasoning", "Let me answer honestly.")
        sess._step_thought = "Let me answer honestly."
        # Non-skill span (e.g. model lane) during turn must NOT prematurely flush thought
        sess._on_trace({"seq": 2, "event": "span_start", "id": "m1", "lane": "model", "name": "deepseek/v4"})
        self.assertEqual(
            [r for r in self.life.chats.read(self.chat) if r.get("event") == "task_step" and r.get("kind") == "thought"],
            [],
        )
        sess._on_trace({"seq": 3, "event": "agent_message", "text": "Here is my answer."})
        sess._in_turn = False
        self.life.busy.discard(self.chat)
        self.assertNotIn(self.chat, self.life.live)

        # 2. Simulate TaskRun idle hibernation 300s later emitting env outcome span_start
        sess._on_trace({"seq": 4, "event": "span_start", "id": "env1", "lane": "env", "name": "outcome"})
        sess._on_trace({"seq": 5, "event": "span_end", "id": "env1"})
        sess._on_trace({"seq": 6, "event": "state", "status": "FINISHED", "reason": "finished"})

        # Must NOT have emitted a stray thought task_step or ghost live entry
        self.assertNotIn(self.chat, self.life.live)
        thought_steps = [
            r for r in self.life.chats.read(self.chat)
            if r.get("event") == "task_step" and r.get("kind") == "thought"
        ]
        self.assertEqual(thought_steps, [])

        # 3. Direct guard: idle _live(chat, "", "") must never fabricate a ghost live entry
        self.life._live(self.chat, "", "")
        self.assertNotIn(self.chat, self.life.live)

        # 4. In-turn skill span_start STILL flushes in-flight thought chronologically and leaves no empty ghost live
        sess._in_turn = True
        self.life.busy.add(self.chat)
        sess._on_live_chunk("reasoning", "Inspecting file before running.")
        sess._on_trace({"seq": 7, "event": "span_start", "id": "sk1", "lane": "skill", "name": "read", "parameters": {"path": "x.py"}})
        thought_steps = [
            r for r in self.life.chats.read(self.chat)
            if r.get("event") == "task_step" and r.get("kind") == "thought"
        ]
        self.assertEqual(len(thought_steps), 1)
        self.assertIn("Inspecting file", thought_steps[0]["text"])
        self.assertEqual((self.life.live.get(self.chat) or {}).get("step", {}).get("skill"), "read")
        sess._on_trace({"seq": 8, "event": "span_end", "id": "sk1"})
        self.assertNotIn(self.chat, self.life.live)

if __name__ == "__main__":
    unittest.main()
