// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/unretire_browser.test.mjs
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

const chrome = process.env.HARNESS_TEST_CHROME
const chromeFlags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)

const fixture = `<!doctype html><html lang="zh" data-theme="light"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;}</style>
<div class="app" data-view="chat">
  <aside class="pg-side"><div class="pg-foot"><button type="button" class="set">Settings</button></div></aside>
  <main class="pg-main"></main>
  <section class="pg-settings"><nav></nav><div class="pane"></div></section>
  <div class="pg-layer"></div>
</div>
<output id="result">RUNNING</output>
<script type="module">
import * as settings from '/js/settings.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions, wireDialogs } from '/js/ui.js'

const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (cond, msg) => { if (!cond) throw new Error(msg) }
const nextFrame = () => new Promise((r) => setTimeout(r, 40))

try {
    setLanguage('zh')
    const state = {
        identities: [
            { id: 'neon', name: 'Neon', current: true, avatar_preset: 'ghost-cyan', places_count: 1, today_cost_usd: 0.05 },
            { id: 'deepseek', name: 'DeepSeek', moved: true, avatar_preset: 'ghost-mint', places_count: 2, today_cost_usd: 0.12 },
        ],
        calls: [],
    }

    window.fetch = async (url, opts) => {
        const u = new URL(url, location.href)
        const method = (opts && opts.method) || 'GET'
        if (u.pathname === '/api/app/settings') {
            return Response.json({
                values: { general: { language: 'zh', theme: 'light' } },
                schema: { general: { language: { type: 'choice', scope: 'global', shown: true, title: { zh: '语言', en: 'Language' } } } },
            })
        }
        if (u.pathname === '/api/agent/settings') {
            return Response.json({
                identity: u.searchParams.get('identity') || 'neon',
                values: { 'agent.model': '' },
                own: {},
                schema: {},
                spaces: {},
            })
        }
        if (u.pathname === '/api/app/persona') {
            const id = u.searchParams.get('identity') || 'neon'
            return Response.json({
                identity: id,
                folder: 'agents/' + id + '/',
                avatar_preset: 'ghost-mint',
                has_avatar: false,
                avatar_mtime: 0,
                files: [{ name: 'SOUL.md', text: 'You are ' + id + '.' }],
            })
        }
        if (u.pathname === '/api/app/about') {
            const id = u.searchParams.get('identity') || 'neon'
            return Response.json({ version: '0.99.0', identity: id, folder: 'agents/' + id + '/', fingerprint: 'abc123' })
        }
        if (u.pathname === '/api/app/models') {
            return Response.json({ models: [] })
        }
        if (u.pathname === '/api/app') {
            return Response.json({ llm: { model: 'deepseek-flash', provider: 'deepseek', ready: true } })
        }
        if (u.pathname === '/api/agent/identities') {
            return Response.json(state.identities.map((x) => ({ ...x })))
        }
        if (u.pathname === '/api/agent/take' && method === 'POST') {
            const body = JSON.parse(opts.body || '{}')
            state.calls.push(body)
            const row = state.identities.find((x) => x.id === body.identity)
            if (body.action === 'unretire' && row) {
                delete row.moved
                return Response.json({ unretired: row.id, name: row.name, was_retired: true, resumed_in_host: true })
            }
            if (body.action === 'retire' && row) {
                row.moved = true
                return Response.json({ retired: row.id, name: row.name, paused_in_host: true })
            }
            return Response.json({ error: 'bad action' }, { status: 400 })
        }
        return Response.json({})
    }

    const app = {
        view: 'chat',
        section: null,
        identity: { id: 'neon', name: 'Neon', avatar_preset: 'ghost-cyan' },
        identities: state.identities.map((x) => ({ ...x })),
        async reloadIdentities() {
            app.identities = state.identities.map((x) => ({ ...x }))
            settings.syncIdentityChrome(app)
        },
        async refresh() {},
        async afterRetire(id) {
            await app.reloadIdentities()
            await settings.openFor(app, 'profile', id)
        },
        async afterUnretire(id) {
            await app.reloadIdentities()
            await settings.openFor(app, 'profile', id)
        },
    }

    settings.actions(app)
    wireActions(document)
    wireDialogs()

    // 1. Light theme: open Settings -> Profile for retired 'deepseek'
    await settings.openFor(app, 'profile', 'deepseek')
    await nextFrame()
    const unretireBtns = $$('[data-act="data-unretire"]')
    check(unretireBtns.length === 2, 'expected top + bottom re-enable buttons when retired, got ' + unretireBtns.length)
    check($$('[data-act="data-retire"]').length === 0, 'retire button hidden while already retired')
    const rLight = unretireBtns[0].getBoundingClientRect()
    check(rLight.width > 40 && rLight.height > 18, 'light theme re-enable button visible')
    check($('.pg-settings .pane').textContent.includes('已在此设备停用'), 'shows retired status text in zh')

    // 2. Settings identity picker shows Retired status for deepseek
    $('[data-act="settings-picker"]').click()
    await nextFrame()
    const menuEl = $('.menu[role="menu"]')
    const menuText = (menuEl && menuEl.textContent) || ''
    check(menuText.includes('已停用'), 'identity picker menu marks retired identity, got: ' + menuText)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await nextFrame()

    // 3. Click Re-enable -> POST unretire -> UI flips back to active with Retire button
    unretireBtns[0].click()
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(state.calls.some((c) => c.action === 'unretire' && c.identity === 'deepseek'), 'unretire API called')
    check($$('[data-act="data-unretire"]').length === 0, 're-enable buttons gone after unretire')
    check($$('[data-act="data-retire"]').length === 1, 'retire button restored after unretire')

    // 4. Dark theme: retire deepseek through confirmation dialog -> immediately flips to Re-enable
    document.documentElement.dataset.theme = 'dark'
    await nextFrame()
    $('[data-act="data-retire"]').click()
    await nextFrame()
    const confirmBtn = $('.dlg [data-default]')
    check(!!confirmBtn, 'retire confirmation dialog opened')
    confirmBtn.click()
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(state.calls.some((c) => c.action === 'retire' && c.identity === 'deepseek'), 'retire API called')
    const darkBtns = $$('[data-act="data-unretire"]')
    check(darkBtns.length === 2, 'dark theme shows re-enable buttons immediately after retiring, got ' + darkBtns.length + ', pane=' + $('.pg-settings .pane').textContent.slice(0, 200))
    const rDark = darkBtns[0].getBoundingClientRect()
    check(rDark.width > 40 && rDark.height > 18, 'dark theme re-enable button visible')

    $('#result').textContent = 'PASS'
} catch (err) {
    $('#result').textContent = 'FAIL: ' + (err && err.stack ? err.stack : String(err))
}
</script>`

const MIME = {
    '.css': 'text/css; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.ttf': 'font/ttf',
}

test('Settings profile retires and re-enables a retired identity in light and dark themes (Chromium)', { skip: !chrome && 'Set HARNESS_TEST_CHROME to an installed Chromium executable' }, async () => {
    const profile = await mkdtemp(join(tmpdir(), 'harness-unretire-'))
    const server = createServer(async (req, res) => {
        const path = new URL(req.url, 'http://localhost').pathname
        if (path === '/') return res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(fixture)
        if (!/^\/(?:tokens\.css|app\.css|archive\/[a-z0-9/_.-]+|js\/[a-z0-9/_.-]+\.js|vendor\/[a-z0-9_.-]+\.js)$/i.test(path)) {
            return res.writeHead(404).end()
        }
        try {
            const data = await readFile(new URL(path.slice(1), staticRoot))
            const ext = path.slice(path.lastIndexOf('.'))
            res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' }).end(data)
        } catch {
            res.writeHead(404).end()
        }
    })
    try {
        await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
        const result = await new Promise((resolve, reject) => {
            let stdout = '', stderr = ''
            const child = spawn(chrome, [
                ...chromeFlags,
                '--headless',
                '--no-first-run',
                '--no-default-browser-check',
                '--disable-background-networking',
                '--lang=zh-CN',
                '--window-size=1280,820',
                '--dump-dom',
                '--virtual-time-budget=6000',
                '--user-data-dir=' + profile,
                'http://127.0.0.1:' + server.address().port,
            ], { signal: AbortSignal.timeout(25000) })
            child.stdout.on('data', (s) => { stdout += s })
            child.stderr.on('data', (s) => { stderr += s })
            child.on('error', reject)
            child.on('close', (code) => resolve({ code, stdout, stderr }))
        })
        assert.equal(result.code, 0, result.stderr)
        const state = /<output id="result">([\s\S]*?)<\/output>/.exec(result.stdout)?.[1]
        assert.equal(state, 'PASS', state === undefined ? result.stderr : state)
    } finally {
        server.closeAllConnections()
        await new Promise((resolve) => server.close(resolve))
        await rm(profile, { recursive: true, force: true, maxRetries: 3 })
    }
})
