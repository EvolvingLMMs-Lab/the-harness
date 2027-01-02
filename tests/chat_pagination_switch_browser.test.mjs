// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/chat_pagination_switch_browser.test.mjs
// End-to-end Desktop GUI verification of cursor pagination (`limit`/`before`/`has_more`),
// scroll anchoring on prepend, and light/dark `.feed-more` rendering in real Chromium.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFile, mkdtemp, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

const chrome = process.env.HARNESS_TEST_CHROME
const chromeFlags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)

const fixture = `<!doctype html><html lang="zh-CN" data-theme="light"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app,.pg-main,.pg-chatarea,.pg-thread{height:100%;margin:0;} .pg-feed{height:480px;overflow-y:auto;}</style>
<div class="app" data-view="chat">
  <main class="pg-main">
    <div class="pg-chatarea">
      <div class="pg-thread">
        <div class="pg-feed" tabindex="-1"></div>
        <button type="button" class="pg-latest" data-act="latest" hidden><span></span></button>
        <div class="pg-findbar" hidden><input type="text"><span class="n"></span></div>
      </div>
    </div>
  </main>
</div>
<output id="result">RUNNING</output>
<script type="module">
import * as thread from '/js/thread.js'
import { mergeChatRecords } from '/js/chat.js'
import { setLanguage } from '/js/i18n.js'
import { on, wireActions } from '/js/ui.js'

const $ = (s) => document.querySelector(s)
const check = (cond, msg) => { if (!cond) throw new Error(msg) }
const nextFrame = () => new Promise((r) => setTimeout(r, 40))

try {
    setLanguage('zh')
    const allRecords = []
    for (let i = 1; i <= 120; i++) {
        allRecords.push({
            seq: i,
            event: i % 2 === 1 ? 'user' : 'reply',
            time: 1000 + i,
            text: 'Message line #' + i + ' — ' + 'detail '.repeat(12),
        })
    }

    let loadOlderCalls = 0
    const app = {
        view: 'chat',
        identity: { id: 'deepseek', name: 'DeepSeek' },
        chat: 'main',
        chats: [{ chat: 'main', kind: 'main', title: 'Main conversation' }],
        life: { places: [], busy: [], stopping: [] },
        records: { main: allRecords.slice(80) }, // initial latest 40 records (seq 81..120)
        pending: {},
        handoff: {},
        live: {},
        loaded: { main: true },
        problems: {},
        hasMore: { main: true },
        loadingOlder: {},
        values: { general: { thinking: 'collapsed' } },
        titles: () => ({ main: 'Main conversation' }),
        row: () => app.chats[0],
        busy: () => false,
        isStopping: () => false,
        showTimeline: false,
        loadOlder: async (chat) => {
            if (!app.hasMore[chat] || app.loadingOlder[chat]) return
            loadOlderCalls += 1
            app.loadingOlder[chat] = true
            thread.draw(app)
            await nextFrame()
            const oldest = app.records[chat][0].seq
            const start = Math.max(0, oldest - 41)
            const older = allRecords.slice(start, oldest - 1)
            app.records[chat] = mergeChatRecords(older, app.records[chat])
            app.hasMore[chat] = start > 0
            delete app.loadingOlder[chat]
            thread.draw(app, { anchorPrepend: true })
        },
    }

    thread.mount(app)
    on('feed-older', () => app.loadOlder(app.chat))
    wireActions(document.body)

    const verifyTheme = async (theme) => {
        document.documentElement.dataset.theme = theme
        // Reset chat state for this theme pass
        app.records.main = allRecords.slice(80)
        app.hasMore.main = true
        delete app.loadingOlder.main
        loadOlderCalls = 0
        thread.reset()
        thread.draw(app)
        await nextFrame()

        const feed = $('.pg-feed')
        const btn = $('.feed-more-btn')
        check(btn, theme + ': .feed-more-btn must render when hasMore is true')
        check(btn.textContent.includes('加载更早消息'), theme + ': button text should say 加载更早消息')
        const btnStyle = getComputedStyle(btn)
        check(btnStyle.color && btnStyle.color !== btnStyle.backgroundColor, theme + ': .feed-more-btn must have readable contrast')
        check(feed.scrollHeight > feed.clientHeight, theme + ': feed must be scrollable')
        check(feed.scrollTop > 0, theme + ': initial render must scroll to bottom')

        // Pin to a specific visible message mid-list (seq 85), then trigger Load earlier and verify scroll anchoring!
        const targetEl = [...feed.querySelectorAll('.pe')].find((el) => el.textContent.includes('Message line #85'))
        check(targetEl, theme + ': Message #85 must exist in initial page')
        feed.scrollTop = Math.max(220, targetEl.offsetTop - 80)
        await nextFrame()
        const beforeTop = targetEl.getBoundingClientRect().top

        btn.click()
        await nextFrame()
        await nextFrame()
        await nextFrame()

        check(loadOlderCalls === 1, theme + ': clicking Load earlier must invoke loadOlder once (got ' + loadOlderCalls + ')')
        check(app.records.main[0].seq === 41, theme + ': oldest record after first page prepend must be seq 41')
        check(app.hasMore.main === true, theme + ': hasMore should stay true with 40 earlier records left')
        const afterTop = targetEl.getBoundingClientRect().top
        check(Math.abs(afterTop - beforeTop) <= 4,
            theme + ': scroll anchoring failed (delta=' + Math.round(afterTop - beforeTop) + 'px, beforeTop=' + Math.round(beforeTop) + ', afterTop=' + Math.round(afterTop) + ', scrollTop=' + feed.scrollTop + ', scrollHeight=' + feed.scrollHeight + ', children=' + feed.children.length + ')')
        // Same DOM element must remain mounted (suffix-preserving prepend!)
        check(document.contains(targetEl), theme + ': existing message DOM node must stay mounted across prepend')

        // Load final older page -> hasMore becomes false and .feed-more disappears.
        $('.feed-more-btn').click()
        await nextFrame()
        await nextFrame()
        await nextFrame()
        check(app.records.main[0].seq === 1, theme + ': oldest record after final page must be seq 1')
        check(app.hasMore.main === false, theme + ': hasMore must become false at seq 1')
        check(!$('.feed-more-btn'), theme + ': .feed-more-btn must disappear when hasMore is false')

        // Another history of the same length replaces the open one: every row shows it, once and in order.
        app.records.main = allRecords.slice(20).map((r) => ({ ...r, text: 'Restored line #' + r.seq + '.' }))
        thread.reset()
        thread.draw(app)
        await nextFrame()
        app.records.main = allRecords.map((r) => ({ ...r, text: 'Restored line #' + r.seq + '.' }))
        thread.draw(app, { anchorPrepend: true })
        await nextFrame()
        const shown = $('.pg-feed').textContent.match(/(Message|Restored) line #\\d+[ .]/g) || []
        check(shown.join() === app.records.main.map((r) => r.text).join(), theme + ': the feed must show the new history (got ' + shown.length + ' rows, first ' + shown[0] + ', last ' + shown.at(-1) + ')')
    }

    await verifyTheme('light')
    await verifyTheme('dark')

    $('#result').textContent = 'PASS:light+dark'
} catch (err) {
    $('#result').textContent = 'FAIL:' + (err && err.stack ? err.stack : String(err))
}
</script>`

const mimeOf = (p) => (
    p.endsWith('.js') || p.endsWith('.mjs') ? 'text/javascript; charset=utf-8'
        : p.endsWith('.css') ? 'text/css; charset=utf-8'
            : p.endsWith('.svg') ? 'image/svg+xml'
                : 'application/octet-stream'
)

test('cursor pagination, scroll anchoring, and light/dark .feed-more in real Chromium', { skip: !chrome }, async () => {
    const srv = createServer(async (req, res) => {
        const u = new URL(req.url, 'http://127.0.0.1')
        if (u.pathname === '/' || u.pathname === '/test') {
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
            res.end(fixture)
            return
        }
        try {
            const rel = u.pathname.replace(/^\/+/, '')
            const data = await readFile(new URL(rel, staticRoot))
            res.writeHead(200, { 'Content-Type': mimeOf(rel) })
            res.end(data)
        } catch {
            res.writeHead(404)
            res.end('not found')
        }
    })
    await new Promise((r) => srv.listen(0, '127.0.0.1', r))
    const { port } = srv.address()
    const userDir = await mkdtemp(join(tmpdir(), 'harness-chrome-pag-'))
    try {
        const out = await new Promise((resolve, reject) => {
            const proc = spawn(chrome, [
                '--headless=new', '--disable-gpu', '--dump-dom',
                '--virtual-time-budget=8000',
                `--user-data-dir=${userDir}`,
                ...chromeFlags,
                `http://127.0.0.1:${port}/test`,
            ], { stdio: ['ignore', 'pipe', 'pipe'] })
            let stdout = '', stderr = ''
            proc.stdout.on('data', (d) => { stdout += d })
            proc.stderr.on('data', (d) => { stderr += d })
            proc.on('error', reject)
            proc.on('close', (code) => {
                if (code !== 0) reject(new Error(`chrome exited ${code}: ${stderr}`))
                else resolve(stdout)
            })
        })
        const m = out.match(/<output id="result">([\s\S]*?)<\/output>/)
        assert.ok(m, 'result element not found in DOM output')
        assert.equal(m[1].trim(), 'PASS:light+dark', m[1])
    } finally {
        srv.close()
        await rm(userDir, { recursive: true, force: true }).catch(() => {})
    }
})
