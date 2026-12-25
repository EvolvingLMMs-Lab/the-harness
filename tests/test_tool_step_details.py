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


if __name__ == "__main__":
    unittest.main()
