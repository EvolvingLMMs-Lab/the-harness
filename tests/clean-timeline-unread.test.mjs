import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import fs from 'node:fs'
import http from 'node:http'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const STATIC_DIR = path.join(REPO_ROOT, 'packages', 'app', 'ui', 'static')

globalThis.location ??= { origin: 'http://127.0.0.1', search: '' }
globalThis.window ??= { location: globalThis.location }
globalThis.document ??= { documentElement: { lang: 'zh' } }

const i18n = await import(pathToFileURL(path.join(STATIC_DIR, 'js', 'i18n.js')).href)
const chat = await import(pathToFileURL(path.join(STATIC_DIR, 'js', 'chat.js')).href)

test('background checks are hidden by default and opt-in collapsed when enabled', () => {
    i18n.setLanguage('zh')
    const records = [
        { seq: 1, event: 'user', text: '前面那句对话', time: 1796520000 },
        { seq: 2, event: 'reply', text: '我记得很清楚。', time: 1796520010 },
        { seq: 3, event: 'reaction', node: 'active_idle', about: 'open quiet time', time: 1796520100 },
        { seq: 4, event: 'woken', why: ['open quiet time'], time: 1796520101 },
        { seq: 5, event: 'task_step', kind: 'skill', skill: 'read', ok: true, args: { path: 'a.py' }, time: 1796520102 },
        { seq: 6, event: 'done', note: 'quiet', time: 1796520104 },
        { seq: 7, event: 'user', text: '你咋没把你的树升级到四平面', time: 1796521000 },
        { seq: 8, event: 'reply', text: '主人，我先查一下。', time: 1796521005 },
    ]

    // Default (hidden): 0 quiet-run rows, all 4 dialogue rows visible
    const hiddenRows = chat.renderFeed(records, { name: 'astra', titles: {}, thinking: 'collapsed', busy: false })
    assert.equal(hiddenRows.length, 4)
    assert.ok(hiddenRows.every((h) => !h.includes('quiet-run') && !h.includes('后台观察')))

    // Collapsed opt-in: 1 quiet-run row between the two turns
    const collapsedRows = chat.renderFeed(records, {
        name: 'astra',
        titles: {},
        thinking: 'collapsed',
        backgroundActivity: 'collapsed',
        busy: false,
    })
    assert.equal(collapsedRows.length, 5)
    assert.ok(collapsedRows[2].includes('class="pe quiet-run"'))
    assert.ok(collapsedRows[2].includes('后台观察'))
})

test('silent background wake running does not inject spurious Working spinner in hidden mode', () => {
    i18n.setLanguage('zh')
    const records = [
        { seq: 1, event: 'user', text: 'hi', time: 1796520000 },
        { seq: 2, event: 'reply', text: 'hello', time: 1796520005 },
    ]
    const model = chat.deriveFeedModel(records, {
        name: 'astra',
        titles: {},
        busy: true,
        runningKind: 'wake',
        backgroundActivity: 'hidden',
        live: null,
        queued: [{ id: 'q1', text: '在忙啥呢？', queued: 1796520100 }],
    })
    assert.equal(model.phase, 'idle')
    assert.equal(model.html.length, 3)
    assert.ok(!model.html.some((h) => h.includes('pe think')))
    assert.ok(model.html[2].includes('pe-unread-wrap'))
    assert.ok(model.html[2].includes('未读'))
    assert.ok(model.html[2].includes('data-act="queue-now"'))
    assert.ok(model.html[2].includes('data-arg="q1"'))
})

test('inline unread bubbles render chronologically after live reply with interrupt, edit, recall, and held resume', () => {
    i18n.setLanguage('zh')
    const records = [
        { seq: 1, event: 'user', text: '第一件事', time: 1796520000 },
    ]
    const html = chat.renderFeed(records, {
        name: 'Neon',
        titles: {},
        busy: true,
        runningKind: 'owner',
        live: { text: '正在处理第一件事…', since: 1796520001 },
        queued: [
            { id: 'q1', text: '顺便看下 PR', queued: 1796520010 },
            { id: 'q2', text: '这条正在改', queued: 1796520020 },
        ],
        queueHeld: true,
        editingQueueId: 'q2',
    })
    // Order: [0] read user bubble -> [1] active live reply -> [2] unread q1 -> [3] editing unread q2
    assert.equal(html.length, 4)
    assert.ok(html[0].includes('data-seq="1"') && !html[0].includes('msg-unread-tag'))
    assert.ok(html[1].includes('pe say live'))
    assert.ok(html[2].includes('data-queue-id="q1"'))
    assert.ok(html[2].includes('已暂停'))
    assert.ok(html[2].includes('data-act="queue-now"'))
    assert.ok(html[2].includes('data-act="queue-resume"'))
    assert.ok(html[2].includes('data-act="queue-edit"'))
    assert.ok(html[2].includes('data-act="queue-remove"'))
    assert.ok(html[3].includes('data-queue-id="q2"'))
    assert.ok(html[3].includes('textarea class="unread-edit"'))
    assert.ok(html[3].includes('data-act="queue-save"'))
    assert.ok(html[3].includes('data-act="queue-cancel"'))
})

test('real Chromium light + dark rendering of clean timeline and inline unread bubbles', async (t) => {
    const chrome = process.env.HARNESS_TEST_CHROME
        || (process.platform === 'win32' ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe' : '')
    if (!chrome || !fs.existsSync(chrome)) {
        t.skip('Chrome binary not available')
        return
    }
    const MIME = {
        '.html': 'text/html; charset=utf-8',
        '.css': 'text/css; charset=utf-8',
        '.js': 'text/javascript; charset=utf-8',
        '.svg': 'image/svg+xml',
    }
    const server = http.createServer((req, res) => {
        const urlPath = (req.url || '/').split('?')[0]
        if (urlPath === '/harness-test.html') {
            res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' })
            res.end(`<!doctype html><html lang="zh"><head><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>body{margin:0;padding:18px;background:var(--ar-bg);color:var(--ar-fg);} .pg-feed{max-width:780px;margin:0 auto;display:flex;flex-direction:column;gap:12px;}</style>
</head><body><div class="pg-feed" id="feed"></div>
<script type="module">
import { setLanguage } from '/js/i18n.js';
import { renderFeed } from '/js/chat.js';
const params = new URLSearchParams(location.search);
document.documentElement.dataset.theme = params.get('theme') || 'light';
setLanguage('zh');
const records = [
  { seq: 1, event: 'user', text: '我感觉你在公共空间里不怎么爱说话，是bug还是确实不爱说话', time: 1796520000 },
  { seq: 2, event: 'reply', text: '主人，我在公共空间里确实偏安静。以后你在房间里点我，或者有句话让我好奇，我会更自然地接一句。', time: 1796520020 },
  { seq: 3, event: 'woken', why: ['open quiet time'], time: 1796520100 },
  { seq: 4, event: 'done', note: 'quiet', time: 1796520105 },
  { seq: 5, event: 'user', text: '你咋没把你的树升级到四平面', time: 1796520500 },
];
const html = renderFeed(records, {
  name: 'astra',
  titles: {},
  busy: true,
  runningKind: 'owner',
  backgroundActivity: 'hidden',
  live: { text: '主人，我先查我这棵树的实际版本和迁移入口…', since: 1796520505 },
  queued: [
    { id: 'q-live', text: '查完顺便把版本对比发我一眼', queued: 1796520520 },
    { id: 'q-edit', text: '另外帮我看下今天日志', queued: 1796520530 },
  ],
  queueHeld: false,
  editingQueueId: 'q-edit',
});
document.getElementById('feed').innerHTML = html.join('');
window.__metrics = {
  rows: document.querySelectorAll('#feed > *').length,
  quietRuns: document.querySelectorAll('.quiet-run').length,
  unreadWraps: document.querySelectorAll('.pe-unread-wrap').length,
  interruptBtns: document.querySelectorAll('[data-act="queue-now"]').length,
  editAreas: document.querySelectorAll('textarea.unread-edit').length,
  overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  bg: getComputedStyle(document.body).backgroundColor,
};
document.title = JSON.stringify(window.__metrics);
</script></body></html>`)
            return
        }
        const safeRel = urlPath.replace(/^\/+/, '')
        const full = path.resolve(STATIC_DIR, safeRel)
        if (!full.startsWith(STATIC_DIR) || !fs.existsSync(full)) {
            res.writeHead(404); res.end('not found'); return
        }
        res.writeHead(200, { 'Content-Type': MIME[path.extname(full)] || 'application/octet-stream' })
        fs.createReadStream(full).pipe(res)
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    try {
        const { port } = server.address()
        const shotDir = process.env.HARNESS_UI_SHOT_DIR || os.tmpdir()
        for (const theme of ['light', 'dark']) {
            const shotPath = path.join(shotDir, `clean-timeline-unread-${theme}.png`)
            const url = `http://127.0.0.1:${port}/harness-test.html?theme=${theme}`
            const { stdout } = await execFileAsync(chrome, [
                '--headless=new',
                '--disable-gpu',
                '--no-sandbox',
                '--window-size=920,760',
                '--virtual-time-budget=3000',
                '--dump-dom',
                url,
            ], { timeout: 20000 })
            const titleMatch = stdout.match(/<title>([^<]+)<\/title>/)
            assert.ok(titleMatch, `expected metrics in title for ${theme}`)
            const m = JSON.parse(titleMatch[1].replaceAll('&quot;', '"'))
            assert.equal(m.quietRuns, 0, `${theme}: quiet-run must be hidden`)
            assert.equal(m.unreadWraps, 2, `${theme}: 2 inline unread bubbles`)
            assert.equal(m.interruptBtns, 1, `${theme}: interrupt button visible on non-editing unread bubble`)
            assert.equal(m.editAreas, 1, `${theme}: inline textarea mounted on editing unread bubble`)
            assert.ok(m.overflowX <= 0, `${theme}: no horizontal overflow (${m.overflowX})`)
            if (theme === 'dark') {
                assert.notEqual(m.bg, 'rgb(255, 255, 255)', 'dark theme canvas must not be white')
            }
            // Also capture real PNG screenshot for visual inspection
            await execFileAsync(chrome, [
                '--headless=new',
                '--disable-gpu',
                '--no-sandbox',
                '--window-size=920,760',
                '--virtual-time-budget=3000',
                `--screenshot=${shotPath}`,
                url,
            ], { timeout: 20000 })
            assert.ok(fs.existsSync(shotPath) && fs.statSync(shotPath).size > 4000)
        }
    } finally {
        server.closeAllConnections?.()
        server.close()
    }
})
