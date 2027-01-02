// C1 real-browser GUI + real HostServer + real AgentWorldRuntime dual-track verification.
//
// Runs on an ephemeral loopback port and isolated temporary directories (never touches
// user home directories or fixed production ports). Uses Playwright when available
// (PLAYWRIGHT_MODULE or installed `playwright`), otherwise drives real Chromium/Chrome/Edge
// directly via Chrome DevTools Protocol (CDP) over Node's built-in WebSocket.
//
// Environment overrides (no hardcoded local paths):
//   HARNESS_TEST_PYTHON / PYTHON  — Python executable (defaults to `python` / `python3`)
//   PLAYWRIGHT_MODULE             — Optional Playwright module path
//   HARNESS_TEST_CHROME / CHROME_PATH — Optional Chromium/Chrome/Edge binary path

import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { delimiter, join, resolve } from 'node:path'
import readline from 'node:readline'
import { fileURLToPath } from 'node:url'

const REPO_ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)))
const PYTHON_BIN = process.env.HARNESS_TEST_PYTHON
    || process.env.PYTHON
    || (process.platform === 'win32' ? 'python' : 'python3')

const PYTHON_DRIVER = String.raw`
import copy
import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

repo_root = Path(os.environ["C1_REPO_ROOT"])
for rel in ("src", "packages/agent", "packages/app", "packages/avatar", "packages/external-agents", "packages/workspace"):
    p = str(repo_root / rel)
    if p not in sys.path:
        sys.path.insert(0, p)

from harness.host import Host
from harness.host.app_client import AppClient as HostAppClient
from harness.host.server import HostServer
from harness.host.tasks import TaskHost
from harness_agent.world import AgentWorldRuntime, AppClient as WorldAppClient, ModelOutput, PathError


class _DetModel:
    def invoke(self, context, *, cancellation=None):
        return ModelOutput(text="gui-ok", usage={"calls": 1.0})


def _path_exists(rt, path):
    try:
        return rt.world.resolve_path(path) is not None
    except PathError:
        return False


def _exec_as(rt, target_path, program_name, args=None):
    caller_id = rt.world.resolve_path("/Agent")
    target_id = rt.world.resolve_path(target_path)
    return rt.world._execute_action(
        target_id=target_id,
        program_name=program_name,
        args=copy.deepcopy(args) if args is not None else {},
        reason="call",
        cause_id="c1_browser",
        event_category=None,
        caller_id=caller_id,
        depth=0,
    )


def _signal_count(rt):
    return sum(
        1
        for rec in rt.world.event_records()
        if rec.get("category") == "signal"
        and isinstance(rec.get("payload"), dict)
        and rec["payload"].get("type") == "local_field_changed"
    )


def _wait_until(pred, timeout=6.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(interval)
    return pred()


tmp_dir = tempfile.TemporaryDirectory(prefix="c1_browser_dual_")
tmp = Path(tmp_dir.name)
app_data = tmp / "app_data"
world_dir = tmp / "world_gui"
cursor_path = world_dir / ".world" / "app_cursor.json"

os.environ["HARNESS_DATA"] = str(app_data)
os.environ["HARNESS_HOME"] = str(tmp / "home")
os.environ["HARNESS_PACKAGE_ROOTS"] = str(repo_root / "packages")

state = {
    "server": None,
    "thread": None,
    "rt": None,
    "human_id": None,
    "agent_id": "agent-gui",
    "agent_token": None,
    "moment_id": None,
    "dm_thread_id": None,
    "stop_replier": threading.Event(),
    "replier_thread": None,
    "replied_ids": set(),
}


def start_host():
    th = TaskHost(app_data)
    srv = HostServer(("127.0.0.1", 0), th)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    state["server"] = srv
    state["thread"] = t
    port = int(srv.server_address[1])
    return srv, f"http://127.0.0.1:{port}", srv.token


def stop_host():
    srv = state.get("server")
    t = state.get("thread")
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            if getattr(srv, "platform", None) is not None:
                srv.platform.close()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
    if t is not None:
        t.join(timeout=5.0)
    state["server"] = None
    state["thread"] = None


def start_agent(base_url):
    client = WorldAppClient(
        base_url,
        state["agent_id"],
        token=state["agent_token"],
        cursor_path=cursor_path,
    )
    rt = AgentWorldRuntime(
        world_id="world-gui",
        root_dir=world_dir,
        participant_id=state["agent_id"],
        app_client=client,
        model_backend=_DetModel(),
    )
    rt.start(connect_app=True)
    state["rt"] = rt

    state["stop_replier"].clear()

    def _auto_reply_loop():
        conv_path = f"/App/聊天/{state['human_id']}"
        while not state["stop_replier"].is_set():
            try:
                if _path_exists(rt, conv_path):
                    conv = rt.world.get_object_by_path(conv_path)
                    for child in rt.world.adjacent_objects(conv.object_id):
                        msg_id = str(child.data.get("id") or child.name)
                        sender = str(child.data.get("sender_id") or "")
                        text = str(child.data.get("text") or "")
                        if sender == state["human_id"] and msg_id not in state["replied_ids"] and text:
                            state["replied_ids"].add(msg_id)
                            _exec_as(
                                rt,
                                "/App/聊天",
                                "发一条消息",
                                {"participant_id": state["human_id"], "text": f"browser-ack: {text}"},
                            )
            except Exception:
                pass
            time.sleep(0.05)

    rth = threading.Thread(target=_auto_reply_loop, daemon=True)
    rth.start()
    state["replier_thread"] = rth
    return rt


def stop_agent():
    state["stop_replier"].set()
    rth = state.get("replier_thread")
    if rth is not None:
        rth.join(timeout=3.0)
    state["replier_thread"] = None
    rt = state.get("rt")
    if rt is not None:
        try:
            rt.stop()
        except Exception:
            pass
    state["rt"] = None


def handle(cmd):
    op = cmd.get("op")
    if op == "init":
        srv, base_url, admin_token = start_host()
        human_id = srv.bootstrap_admin_id
        state["human_id"] = human_id
        host = Host(base_url, admin_token)
        gui = HostAppClient(host)

        # Create partner so desktop GUI lists Agent GUI in Messages, Moments, and Calendar.
        host.post("/api/partners", {
            "partner_id": state["agent_id"],
            "display_name": "Agent GUI",
            "persona": "C1 Dual Track Partner",
        })
        if srv.auth.get_participant(state["agent_id"]) is None:
            srv.auth.create_participant(
                participant_id=state["agent_id"],
                display_name="Agent GUI",
                granted_by=human_id,
            )
        state["agent_token"] = srv.auth.issue_token(state["agent_id"], label="gui-agent")["token"]
        rt = start_agent(base_url)

        # Ensure DM thread exists so Messages list has Agent GUI immediately.
        dm_tid = gui.talk_dm(state["agent_id"])["thread"]["thread_id"]
        state["dm_thread_id"] = dm_tid

        # Agent publishes a Moment via /App/朋友圈:发一条.
        rec_m, exc_m = _exec_as(rt, "/App/朋友圈", "发一条", {"text": "c1 browser sunrise moment"})
        assert exc_m is None and rec_m.status == "ok", (rec_m, exc_m)
        state["moment_id"] = rec_m.result["moment"]["id"]

        # Schedule today's events for both Human and Agent GUI so Calendar shows them immediately.
        now_local = datetime.datetime.now().astimezone()
        day_start = now_local.replace(hour=10, minute=0, second=0, microsecond=0)
        day_mid = now_local.replace(hour=11, minute=0, second=0, microsecond=0)
        day_end = now_local.replace(hour=12, minute=0, second=0, microsecond=0)
        host.post("/api/calendar/events", {
            "owner_id": state["agent_id"],
            "title": "C1 Browser Standup",
            "start": day_start.isoformat(),
            "end": day_mid.isoformat(),
        })
        rec_c, exc_c = _exec_as(
            rt,
            "/App/日历",
            "创建日程",
            {"title": "Agent GUI Sync", "start": day_mid.isoformat(), "end": day_end.isoformat()},
        )
        assert exc_c is None and rec_c.status == "ok", (rec_c, exc_c)

        return {
            "ok": True,
            "base_url": base_url,
            "token": admin_token,
            "human_id": human_id,
            "agent_id": state["agent_id"],
            "dm_thread_id": dm_tid,
            "moment_id": state["moment_id"],
        }

    if op == "verify_moment_comment_in_agent":
        expected_text = str(cmd.get("text") or "")
        rt = state["rt"]
        mom_path = f"/App/朋友圈/{state['moment_id']}"
        sse_arrived = _wait_until(
            lambda: _path_exists(rt, mom_path)
            and int(rt.world.get_object_by_path(mom_path).data.get("comment_count", 0)) >= 1,
            timeout=6.0,
        )
        # Also read via Agent /App/朋友圈:读 to verify full comment text from the unified App SSOT.
        rec_feed, exc_feed = _exec_as(rt, "/App/朋友圈", "读", {})
        items = (rec_feed.result or {}).get("items", []) if exc_feed is None and isinstance(rec_feed.result, dict) else []
        target = next((m for m in items if (m.get("moment_id") or m.get("id")) == state["moment_id"]), None)
        text_found = bool(
            target
            and any(str(c.get("text") or "") == expected_text for c in (target.get("comments") or []))
        )
        return {"ok": True, "found": bool(sse_arrived and text_found), "sse_arrived": bool(sse_arrived), "text_found": text_found}

    if op == "trigger_terminal_approval":
        srv = state["server"]
        rt = state["rt"]
        srv.acl.set_rule("terminal", "ws-gui", state["agent_id"], "exec", "require_approval", updated_by=state["human_id"])
        rec, _ = _exec_as(
            rt,
            "/App/Terminal",
            "执行一条命令",
            {"command": "echo gui_browser_ok", "workspace_id": "ws-gui"},
        )
        assert rec.status == "failed" and rec.error.get("code") == "approval_required", rec
        apr_id = rec.error["details"]["approval_id"]
        # Wait briefly for approval.requested SSE if emitted, then snapshot signal count before GUI click.
        _wait_until(
            lambda: (rt.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}).get("approval_id") == apr_id,
            timeout=3.0,
        )
        sig_before = _signal_count(rt)
        return {"ok": True, "approval_id": apr_id, "sig_before": sig_before}

    if op == "verify_after_approve_once":
        srv = state["server"]
        rt = state["rt"]
        apr_id = str(cmd["approval_id"])
        sig_before = int(cmd["sig_before"])
        row = srv.approvals.get(apr_id)
        arrived = _wait_until(
            lambda: (rt.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}).get("approval_id") == apr_id
            and (rt.world.get_object_by_path("/App/Terminal").data.get("last_approval") or {}).get("status") == "approved"
            and _signal_count(rt) > sig_before,
            timeout=6.0,
        )
        sig_after = _signal_count(rt)
        return {
            "ok": True,
            "approval_status": row.get("status") if row else None,
            "decided_in_agent": bool(arrived),
            "sig_before": sig_before,
            "sig_after": sig_after,
        }

    if op == "grant_acl_and_retry":
        srv = state["server"]
        rt = state["rt"]
        base_url = f"http://127.0.0.1:{int(srv.server_address[1])}"
        host = Host(base_url, srv.token)
        # Step 2: explicitly grant ACL via PUT /api/acl, then verify Agent retry succeeds 200.
        from harness.sdk import open_url
        with open_url(
            f"{base_url}/api/acl",
            body={
                "object_kind": "terminal",
                "object_id": "ws-gui",
                "subject_id": state["agent_id"],
                "action": "exec",
                "effect": "allow",
            },
            headers={"Authorization": f"Bearer {srv.token}"},
            method="PUT",
        ) as resp:
            acl_status = int(getattr(resp, "status", 200) or 200)
        rec, exc = _exec_as(
            rt,
            "/App/Terminal",
            "执行一条命令",
            {"command": "echo gui_browser_ok", "workspace_id": "ws-gui"},
        )
        return {
            "ok": True,
            "acl_status": acl_status,
            "exec_status": rec.status,
            "stdout": str((rec.result or {}).get("stdout") or "") if isinstance(rec.result, dict) else "",
            "error": str(exc) if exc else None,
        }

    if op == "restart_host":
        stop_agent()
        stop_host()
        srv, base_url, admin_token = start_host()
        start_agent(base_url)
        return {
            "ok": True,
            "base_url": base_url,
            "token": admin_token,
        }

    if op == "shutdown":
        stop_agent()
        stop_host()
        tmp_dir.cleanup()
        return {"ok": True}

    return {"ok": False, "error": f"unknown op: {op}"}


for raw_line in sys.stdin:
    line = raw_line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
        res = handle(req)
    except Exception as exc:
        res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    if req.get("op") == "shutdown":
        break
`

function findBrowserExecutable() {
    const candidates = [
        process.env.HARNESS_TEST_CHROME,
        process.env.CHROME_PATH,
        ...(process.platform === 'win32'
            ? [
                'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
                'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
                'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
                'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
            ]
            : process.platform === 'darwin'
                ? [
                    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                    '/Applications/Chromium.app/Contents/MacOS/Chromium',
                    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
                ]
                : [
                    '/usr/bin/chromium',
                    '/usr/bin/chromium-browser',
                    '/usr/bin/google-chrome',
                    '/usr/bin/google-chrome-stable',
                ]),
    ].filter(Boolean)
    return candidates.find(p => existsSync(p)) || null
}

async function launchBrowserDriver() {
    // Prefer Playwright when explicitly configured or installed.
    try {
        const modName = process.env.PLAYWRIGHT_MODULE || 'playwright'
        const pw = await import(modName)
        const chromium = pw.chromium || pw.default?.chromium
        if (chromium) {
            const executablePath = process.env.HARNESS_TEST_CHROME || process.env.CHROME_PATH || undefined
            const browser = await chromium.launch({ headless: true, executablePath })
            const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
            const page = await context.newPage()
            const consoleErrors = []
            const pageErrors = []
            page.on('console', msg => {
                if (msg.type() === 'error') consoleErrors.push(msg.text())
            })
            page.on('pageerror', err => pageErrors.push(String(err?.message || err)))
            return {
                mode: 'playwright',
                consoleErrors,
                pageErrors,
                async goto(url) {
                    await page.goto(url, { waitUntil: 'domcontentloaded' })
                },
                async reload() {
                    await page.reload({ waitUntil: 'domcontentloaded' })
                },
                async evaluate(fnOrExpr) {
                    return page.evaluate(fnOrExpr)
                },
                async close() {
                    await browser.close()
                },
            }
        }
    } catch {
        // Fall back to direct Chromium CDP below.
    }

    const exe = findBrowserExecutable()
    if (!exe) {
        throw new Error('No Chromium/Chrome/Edge executable found; set HARNESS_TEST_CHROME or install playwright')
    }

    const profileDir = await mkdtemp(join(tmpdir(), 'c1-cdp-profile-'))
    const flags = [
        '--headless=new',
        '--remote-debugging-port=0',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-gpu',
        '--disable-background-networking',
        '--window-size=1280,900',
        `--user-data-dir=${profileDir}`,
        ...(process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox'] : []),
        'about:blank',
    ]
    const child = spawn(exe, flags, { stdio: ['ignore', 'pipe', 'pipe'] })
    let stderrBuf = ''
    const wsUrl = await new Promise((resolveUrl, rejectUrl) => {
        const timer = setTimeout(() => rejectUrl(new Error(`Timed out waiting for CDP URL. stderr:\n${stderrBuf}`)), 15000)
        child.stderr.on('data', chunk => {
            stderrBuf += chunk.toString('utf-8')
            const match = /DevTools listening on (ws:\/\/[^\s]+)/.exec(stderrBuf)
            if (match) {
                clearTimeout(timer)
                resolveUrl(match[1])
            }
        })
        child.on('error', err => { clearTimeout(timer); rejectUrl(err) })
        child.on('exit', code => {
            clearTimeout(timer)
            rejectUrl(new Error(`Browser exited early (${code}). stderr:\n${stderrBuf}`))
        })
    })

    // Discover page target WebSocket from DevTools HTTP endpoint.
    const parsedWs = new URL(wsUrl)
    const targetsResp = await fetch(`http://${parsedWs.host}/json/list`)
    const targets = await targetsResp.json()
    const pageTarget = targets.find(t => t.type === 'page' && t.webSocketDebuggerUrl)
    if (!pageTarget) throw new Error('No CDP page target found')

    const ws = new WebSocket(pageTarget.webSocketDebuggerUrl)
    await new Promise((res, rej) => {
        ws.addEventListener('open', res, { once: true })
        ws.addEventListener('error', rej, { once: true })
    })

    let nextId = 1
    const pending = new Map()
    const consoleErrors = []
    const pageErrors = []
    const loadWaiters = []

    ws.addEventListener('message', event => {
        const msg = JSON.parse(String(event.data))
        if (msg.id && pending.has(msg.id)) {
            const { resolve: res, reject: rej } = pending.get(msg.id)
            pending.delete(msg.id)
            if (msg.error) rej(new Error(msg.error.message || JSON.stringify(msg.error)))
            else res(msg.result)
            return
        }
        if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
            const text = (msg.params.args || []).map(a => a.value ?? a.description ?? '').join(' ')
            consoleErrors.push(text)
        } else if (msg.method === 'Runtime.exceptionThrown') {
            const ex = msg.params?.exceptionDetails
            pageErrors.push(ex?.exception?.description || ex?.text || 'uncaught exception')
        } else if (msg.method === 'Page.loadEventFired') {
            while (loadWaiters.length) loadWaiters.shift()()
        }
    })

    function cdp(method, params = {}) {
        const id = nextId++
        return new Promise((res, rej) => {
            pending.set(id, { resolve: res, reject: rej })
            ws.send(JSON.stringify({ id, method, params }))
        })
    }

    await cdp('Page.enable')
    await cdp('Runtime.enable')
    await cdp('Emulation.setDeviceMetricsOverride', {
        width: 1280,
        height: 900,
        deviceScaleFactor: 1,
        mobile: false,
    })

    function waitForLoad(timeoutMs = 15000) {
        return new Promise((res, rej) => {
            const t = setTimeout(() => rej(new Error('Timed out waiting for Page.loadEventFired')), timeoutMs)
            loadWaiters.push(() => { clearTimeout(t); res() })
        })
    }

    return {
        mode: 'cdp',
        consoleErrors,
        pageErrors,
        async goto(url) {
            const loaded = waitForLoad()
            await cdp('Page.navigate', { url })
            await loaded
        },
        async reload() {
            const loaded = waitForLoad()
            await cdp('Page.reload', { ignoreCache: true })
            await loaded
        },
        async evaluate(fnOrExpr) {
            const expression = typeof fnOrExpr === 'function' ? `(${fnOrExpr.toString()})()` : String(fnOrExpr)
            const out = await cdp('Runtime.evaluate', {
                expression,
                awaitPromise: true,
                returnByValue: true,
            })
            if (out.exceptionDetails) {
                throw new Error(out.exceptionDetails.exception?.description || out.exceptionDetails.text || 'evaluate failed')
            }
            return out.result?.value
        },
        async close() {
            try { ws.close() } catch { /* ignore */ }
            try { child.kill() } catch { /* ignore */ }
            await new Promise(r => setTimeout(r, 200))
            await rm(profileDir, { recursive: true, force: true, maxRetries: 3 })
        },
    }
}

async function waitFor(driver, predicateExpr, { timeoutMs = 15000, intervalMs = 100, label = 'condition' } = {}) {
    const deadline = Date.now() + timeoutMs
    let lastVal = null
    while (Date.now() < deadline) {
        lastVal = await driver.evaluate(predicateExpr)
        if (lastVal) return lastVal
        await new Promise(r => setTimeout(r, intervalMs))
    }
    let diag = ''
    try {
        diag = await driver.evaluate(`JSON.stringify({
            view: window.harnessApp?.view,
            page: document.querySelector('.app')?.dataset?.unifiedPage,
            identity: window.harnessApp?.identity?.id,
            identities: (window.harnessApp?.identities || []).map(i => i.id),
            consoleErrorsCount: 0,
            pcText: (document.querySelector('.pc-body')?.innerText || '').slice(0, 260),
            pcHtml: (document.querySelector('.pc-body')?.innerHTML || '').slice(0, 260),
        })`)
    } catch { /* ignore */ }
    throw new Error(`Timed out after ${timeoutMs}ms waiting for ${label} (last=${JSON.stringify(lastVal)}, diag=${diag})`)
}

function startPythonBackend() {
    const pyPathParts = [
        join(REPO_ROOT, 'src'),
        join(REPO_ROOT, 'packages', 'agent'),
        join(REPO_ROOT, 'packages', 'app'),
        join(REPO_ROOT, 'packages', 'avatar'),
        join(REPO_ROOT, 'packages', 'external-agents'),
        join(REPO_ROOT, 'packages', 'workspace'),
    ]
    const env = {
        ...process.env,
        C1_REPO_ROOT: REPO_ROOT,
        PYTHONPATH: [
            ...pyPathParts,
            ...(process.env.PYTHONPATH ? [process.env.PYTHONPATH] : []),
        ].join(delimiter),
        PYTHONUTF8: '1',
    }
    const proc = spawn(PYTHON_BIN, ['-u', '-c', PYTHON_DRIVER], {
        cwd: REPO_ROOT,
        env,
        stdio: ['pipe', 'pipe', 'pipe'],
    })
    let stderr = ''
    proc.stderr.on('data', chunk => { stderr += chunk.toString('utf-8') })
    const rl = readline.createInterface({ input: proc.stdout })
    const lineQueue = []
    const waiters = []
    rl.on('line', line => {
        if (waiters.length) waiters.shift()(line)
        else lineQueue.push(line)
    })

    async function call(payload) {
        proc.stdin.write(JSON.stringify(payload) + '\n')
        const raw = await new Promise((res, rej) => {
            if (lineQueue.length) return res(lineQueue.shift())
            const timer = setTimeout(() => rej(new Error(`Python backend timeout on ${payload.op}. stderr:\n${stderr}`)), 25000)
            waiters.push(line => { clearTimeout(timer); res(line) })
            proc.once('exit', code => {
                clearTimeout(timer)
                rej(new Error(`Python backend exited (${code}) during ${payload.op}. stderr:\n${stderr}`))
            })
        })
        const parsed = JSON.parse(raw)
        if (!parsed.ok) {
            throw new Error(`Python backend op=${payload.op} failed: ${parsed.error}\nstderr:\n${stderr}`)
        }
        return parsed
    }

    async function close() {
        try {
            await call({ op: 'shutdown' })
        } catch {
            // ignore on cleanup
        }
        rl.close()
        try { proc.kill() } catch { /* ignore */ }
    }

    return { call, close, getStderr: () => stderr }
}

async function openCalendarAndVerify(browser, label) {
    await browser.evaluate(`document.querySelector('[data-rail-page="calendar"]').click()`)
    await waitFor(browser, `Boolean(document.querySelector('.pc-agent-slot button'))`, {
        label: `Calendar agent picker (${label})`,
    })
    await browser.evaluate(`(() => {
        const btn = document.querySelector('.pc-agent-slot button');
        if (btn && !btn.textContent.includes('Agent GUI')) {
            btn.click();
        }
    })()`)
    await waitFor(browser, `(() => {
        const btn = document.querySelector('.pc-agent-slot button');
        if (btn && btn.textContent.includes('Agent GUI')) return true;
        const opt = [...document.querySelectorAll('.menu button, .us-agent-opt')]
            .find(el => el.textContent && el.textContent.includes('Agent GUI'));
        if (!opt) return false;
        opt.click();
        return true;
    })()`, { label: `Select Agent GUI calendar (${label})` })
    await waitFor(browser, `(() => {
        const body = document.querySelector('.pc-body');
        return Boolean(body && body.textContent && body.textContent.includes('Agent GUI Sync') && body.textContent.includes('C1 Browser Standup'));
    })()`, { label })
}

async function main() {
    const backend = startPythonBackend()
    let browser = null
    try {
        const init = await backend.call({ op: 'init' })
        browser = await launchBrowserDriver()
        console.log(`[C1 browser] driver=${browser.mode} host=${init.base_url} agent=${init.agent_id}`)

        // Open real desktop GUI page served by HostServer at `/`
        await browser.goto(`${init.base_url}/?token=${encodeURIComponent(init.token)}`)

        // Wait for unified shell and rail to mount.
        await waitFor(browser, `Boolean(document.querySelector('.pg-rail [data-rail-page="messages"]'))`, {
            label: 'unified shell rail',
        })

        // ── Step 1: Messages page real-time bidirectional DM ──
        await browser.evaluate(`document.querySelector('[data-rail-page="messages"]').click()`)
        await waitFor(browser, `(() => {
            const items = [...document.querySelectorAll('.tk-list button, .tk-list .tk-thread, .tk-list [data-tk-key]')];
            const hit = items.find(el => el.textContent && el.textContent.includes('Agent GUI'));
            if (!hit) return false;
            hit.click();
            return true;
        })()`, { label: 'Agent GUI thread in Messages list' })

        await waitFor(browser, `Boolean(document.querySelector('.msg-textarea'))`, { label: 'Messages textarea' })
        const sentText = 'hello from real browser gui'
        await browser.evaluate(`(() => {
            const ta = document.querySelector('.msg-textarea');
            ta.focus();
            ta.value = ${JSON.stringify(sentText)};
            ta.dispatchEvent(new Event('input', { bubbles: true }));
            const sendBtn = document.querySelector('.tk-send');
            if (!sendBtn || sendBtn.disabled) throw new Error('tk-send button not enabled');
            sendBtn.click();
        })()`)

        // Wait for live Agent reply WITHOUT reloading!
        const expectedReply = `browser-ack: ${sentText}`
        await waitFor(browser, `(() => {
            const rows = document.querySelector('.tk-rows');
            return Boolean(rows && rows.textContent && rows.textContent.includes(${JSON.stringify(expectedReply)}));
        })()`, { label: 'live Agent reply in Messages stage' })
        console.log('[C1 browser] Step 1 PASS: real-time bidirectional Messages verified')

        // ── Step 2: Moments page + comment sync to Agent world + Calendar page ──
        await browser.evaluate(`document.querySelector('[data-rail-page="moments"]').click()`)
        await waitFor(browser, `(() => {
            const posts = [...document.querySelectorAll('.mom-post')];
            return posts.some(p => p.textContent && p.textContent.includes('c1 browser sunrise moment'));
        })()`, { label: 'Agent moment in Moments feed' })

        const momentComment = 'browser moment comment'
        await browser.evaluate(`(() => {
            const post = [...document.querySelectorAll('.mom-post')]
                .find(p => p.textContent && p.textContent.includes('c1 browser sunrise moment'));
            if (!post) throw new Error('missing moment post');
            post.querySelector('[data-reply]').click();
        })()`)
        await waitFor(browser, `Boolean(document.querySelector('.mom-reply input'))`, { label: 'moment reply input' })
        await browser.evaluate(`(() => {
            const form = document.querySelector('.mom-reply');
            const inp = form.querySelector('input');
            inp.focus();
            inp.value = ${JSON.stringify(momentComment)};
            inp.dispatchEvent(new Event('input', { bubbles: true }));
            form.querySelector('button[type="submit"]').click();
        })()`)

        await waitFor(browser, `(() => {
            const well = document.querySelector('.mom-reply-well');
            return Boolean(well && well.textContent && well.textContent.includes(${JSON.stringify(momentComment)}));
        })()`, { label: 'submitted comment rendered in Moments' })

        const momSync = await backend.call({ op: 'verify_moment_comment_in_agent', text: momentComment })
        assert.equal(momSync.found, true, 'Agent world must receive browser moment comment via SSE')

        // Switch to Calendar page and verify events from both participants appear.
        await openCalendarAndVerify(browser, 'Calendar page rendering scheduled events')
        console.log('[C1 browser] Step 2 PASS: Moments comment SSE sync & Calendar same-source verified')

        // ── Step 3: Approval Inbox real click (Calibration #1 two-step verification) ──
        const aprInfo = await backend.call({ op: 'trigger_terminal_approval' })
        const approvalId = aprInfo.approval_id

        // Step 3①: Wait for real-time Approval Inbox badge == "1", open inbox, click "批准一次" (data-allow).
        await waitFor(browser, `(() => {
            const badge = document.querySelector('.rail-inbox .rail-badge');
            return Boolean(badge && badge.textContent.trim() === '1');
        })()`, { label: 'Approval Inbox badge showing 1 pending approval' })

        await browser.evaluate(`document.querySelector('.rail-inbox').click()`)
        await waitFor(browser, `Boolean(document.querySelector('[data-approval-id=${JSON.stringify(approvalId)}] button[data-allow]'))`, {
            label: 'approval card allow-once button',
        })
        await browser.evaluate(`document.querySelector('[data-approval-id=${JSON.stringify(approvalId)}] button[data-allow]').click()`)

        // Verify badge returns to 0 (disappears).
        await waitFor(browser, `!document.querySelector('.rail-inbox .rail-badge')`, {
            label: 'Approval Inbox badge cleared to 0',
        })

        const afterOnce = await backend.call({
            op: 'verify_after_approve_once',
            approval_id: approvalId,
            sig_before: aprInfo.sig_before,
        })
        assert.equal(afterOnce.approval_status, 'approved', 'Approval record must transition to approved')
        assert.equal(afterOnce.decided_in_agent, true, 'approval.decided must reach Agent /App/Terminal via SSE')
        assert.ok(
            afterOnce.sig_after > afterOnce.sig_before,
            `approval.decided must trigger Layer 3 local_field_changed (before=${afterOnce.sig_before}, after=${afterOnce.sig_after})`,
        )

        // Step 3②: Explicitly allow ACL via PUT /api/acl, then verify Agent retry executes 200 OK.
        const retryRes = await backend.call({ op: 'grant_acl_and_retry' })
        assert.equal(retryRes.acl_status, 200, 'PUT /api/acl must return 200')
        assert.equal(retryRes.exec_status, 'ok', `Agent Terminal retry must succeed after ACL grant: ${retryRes.error}`)
        assert.ok(retryRes.stdout.includes('gui_browser_ok'), `Unexpected terminal stdout: ${retryRes.stdout}`)
        console.log('[C1 browser] Step 3 PASS: Approval Inbox click -> badge 0 + approval.decided + field delta -> PUT /api/acl + retry 200 verified')

        // ── Step 4a: Force browser page reload -> all state retained ──
        await browser.reload()
        await waitFor(browser, `Boolean(document.querySelector('.pg-rail [data-rail-page="messages"]'))`, {
            label: 'rail after reload',
        })

        await browser.evaluate(`document.querySelector('[data-rail-page="messages"]').click()`)
        await waitFor(browser, `(() => {
            const items = [...document.querySelectorAll('.tk-list button, .tk-list .tk-thread, .tk-list [data-tk-key]')];
            const hit = items.find(el => el.textContent && el.textContent.includes('Agent GUI'));
            if (!hit) return false;
            hit.click();
            return true;
        })()`, { label: 'Agent GUI thread after reload' })
        await waitFor(browser, `(() => {
            const rows = document.querySelector('.tk-rows');
            return Boolean(rows && rows.textContent && rows.textContent.includes(${JSON.stringify(sentText)}) && rows.textContent.includes(${JSON.stringify(expectedReply)}));
        })()`, { label: 'DM messages persisted after reload' })

        await browser.evaluate(`document.querySelector('[data-rail-page="moments"]').click()`)
        await waitFor(browser, `(() => {
            const feed = document.querySelector('.mom-feed');
            return Boolean(feed && feed.textContent && feed.textContent.includes('c1 browser sunrise moment') && feed.textContent.includes(${JSON.stringify(momentComment)}));
        })()`, { label: 'Moments + comment persisted after reload' })

        await openCalendarAndVerify(browser, 'Calendar persisted after reload')

        const badgeAfterReload = await browser.evaluate(`Boolean(document.querySelector('.rail-inbox .rail-badge'))`)
        assert.equal(badgeAfterReload, false, 'Approval badge must remain cleared after reload')
        console.log('[C1 browser] Step 4a PASS: page.reload() persistence verified')

        // ── Step 4b: Restart HostServer (same app_data) & reopen page -> all state retained ──
        const restarted = await backend.call({ op: 'restart_host' })
        await browser.goto(`${restarted.base_url}/?token=${encodeURIComponent(restarted.token)}`)
        await waitFor(browser, `Boolean(document.querySelector('.pg-rail [data-rail-page="messages"]'))`, {
            label: 'rail after HostServer restart',
        })

        await browser.evaluate(`document.querySelector('[data-rail-page="messages"]').click()`)
        await waitFor(browser, `(() => {
            const items = [...document.querySelectorAll('.tk-list button, .tk-list .tk-thread, .tk-list [data-tk-key]')];
            const hit = items.find(el => el.textContent && el.textContent.includes('Agent GUI'));
            if (!hit) return false;
            hit.click();
            return true;
        })()`, { label: 'Agent GUI thread after HostServer restart' })
        await waitFor(browser, `(() => {
            const rows = document.querySelector('.tk-rows');
            return Boolean(rows && rows.textContent && rows.textContent.includes(${JSON.stringify(expectedReply)}));
        })()`, { label: 'DM messages persisted after HostServer restart' })

        await browser.evaluate(`document.querySelector('[data-rail-page="moments"]').click()`)
        await waitFor(browser, `(() => {
            const feed = document.querySelector('.mom-feed');
            return Boolean(feed && feed.textContent && feed.textContent.includes('c1 browser sunrise moment') && feed.textContent.includes(${JSON.stringify(momentComment)}));
        })()`, { label: 'Moments + comment persisted after HostServer restart' })

        await openCalendarAndVerify(browser, 'Calendar persisted after HostServer restart')

        const badgeAfterRestart = await browser.evaluate(`Boolean(document.querySelector('.rail-inbox .rail-badge'))`)
        assert.equal(badgeAfterRestart, false, 'Approval badge must remain cleared after HostServer restart')

        // Assert zero console.error and zero pageerror across the entire session!
        assert.deepEqual(browser.consoleErrors, [], `Unexpected browser console.error: ${JSON.stringify(browser.consoleErrors)}`)
        assert.deepEqual(browser.pageErrors, [], `Unexpected browser pageerror: ${JSON.stringify(browser.pageErrors)}`)
        console.log('[C1 browser] Step 4b PASS: HostServer restart persistence & zero console/page errors verified')
        console.log('C1_GUI_DUAL_TRACK_BROWSER: PASS')
    } finally {
        if (browser) await browser.close()
        await backend.close()
    }
}

main().catch(err => {
    console.error('C1_GUI_DUAL_TRACK_BROWSER: FAIL:', err)
    process.exitCode = 1
})
