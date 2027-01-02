// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/chat_restored_browser.test.mjs
// The whole page stays open while the host gets another history (a restored backup).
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
const mime = { js: 'text/javascript', css: 'text/css', svg: 'image/svg+xml', html: 'text/html; charset=utf-8' }
const LINES = 420, PAGE = 200

// Runs in the page beside the app and posts what it saw.
const driver = `<script type="module">
const app = () => window.harnessApp
const post = (path, body) => fetch(path, { method: 'POST', body: JSON.stringify(body || {}) }).then((r) => r.json())
const until = async (what, test) => {
    for (let i = 0; i < 400; i++) { if (await test()) return; await new Promise((r) => setTimeout(r, 25)) }
    throw new Error('timed out: ' + what + ' chat=' + app()?.chat + ' feed=' + shown().length + ' ' + shown().at(-1))
}
const shown = () => (document.querySelector('.pg-feed')?.textContent.match(/[A-Z][a-z]+ line \\d+[.]/g) || [])
// The end of a history, each line once and in order: one page of it at least, or all of it.
const is = (name, least = ${PAGE}) => () => {
    const rows = shown(), from = ${LINES} - rows.length + 1
    return rows.length >= least && rows.every((row, i) => row === name + ' line ' + (from + i) + '.')
}
const older = async (name) => {
    await until('all of ' + name, async () => { await app().loadOlder('main'); return is(name, ${LINES})() })
}
try {
    await until('start', () => app()?.identity?.id)
    await app().openChat('main')
    await until('Alpha', is('Alpha'))
    await older('Alpha')
    await post('/test/history', { name: 'Bravo' })
    await until('Bravo, as long as Alpha', is('Bravo'))
    // An older page of Bravo is still on its way when Carol replaces it.
    await post('/test/hold', {})
    const late = app().loadOlder('main')
    await post('/test/history', { name: 'Carol' })
    await until('Carol', is('Carol'))
    await post('/test/release', {})
    await late
    await until('Carol without Bravo', is('Carol'))
    await older('Carol')
    // Another chat is open, and the backup does not have it.
    await app().openChat('side')
    await until('the side chat', () => shown().join() === 'Side line 1.')
    document.querySelector('textarea').value = 'not sent yet'
    await post('/test/history', { name: 'Delta', side: false })
    await until('the side chat to go', () => !shown().length && document.querySelector('.pg-feed .st-problem'))
    if (document.querySelector('textarea').value !== 'not sent yet') throw new Error('the typed text is lost')
    await app().openChat('main')
    await until('Delta', is('Delta'))
    await post('/test/result', { ok: true })
} catch (err) { await post('/test/result', { ok: false, error: String(err && err.stack || err) }) }
</script>`

test('an open page follows a history that a backup replaced', { skip: !chrome, timeout: 60000 }, async () => {
    let history = { name: 'Alpha', side: true, id: 1 }, held = null, letGo = () => {}, finish
    const result = new Promise((resolve) => { finish = resolve })
    const chats = () => [{ chat: 'main', kind: 'main', title: 'Main' }, ...(history.side ? [{ chat: 'side', kind: 'chat', title: 'Side' }] : [])]
    const record = (name, seq) => ({ seq, event: seq % 2 ? 'user' : 'reply', time: 1000 + seq, text: `${name} line ${seq}.` })
    const read = (q) => {
        const { name } = history, chat = q.get('chat') || 'main'
        const rows = chat === 'side' ? [record('Side', 1)] : Array.from({ length: LINES }, (_, i) => record(name, i + 1))
        const before = Number(q.get('before') || 0) || Infinity, after = Number(q.get('after') || 0), limit = Number(q.get('limit') || 0) || rows.length
        const some = rows.filter((r) => r.seq < before && r.seq > after), records = some.slice(-limit)
        return { chat, history: String(history.id), records, has_more: some.length > records.length, newest_seq: rows.length, busy: false, live: null, meta: { title: chat } }
    }
    const srv = createServer(async (req, res) => {
        const u = new URL(req.url, 'http://127.0.0.1')
        const json = (value, status = 200) => { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(value)) }
        let body = ''
        for await (const part of req) body += part
        if (u.pathname === '/test/history') { history = { side: true, ...JSON.parse(body), id: history.id + 1 }; return json({}) }
        if (u.pathname === '/test/hold') { held = new Promise((resolve) => { letGo = resolve }); return json({}) }
        if (u.pathname === '/test/release') { letGo(); held = null; return json({}) }
        if (u.pathname === '/test/result') { json({}); return finish(JSON.parse(body)) }
        if (u.pathname === '/api/agent/identities') return json([{ id: 'juniper', name: 'Juniper', current: true }])
        if (u.pathname === '/api/agent/chats') return json({ chats: chats() })
        if (u.pathname === '/api/agent/life') return json({ places: [], busy: [], stopping: [] })
        if (u.pathname === '/api/agent/chat') {
            if (u.searchParams.get('chat') === 'side' && !history.side) return json({ error: "no chat 'side'", code: 'no_chat' }, 400)
            const answer = read(u.searchParams)
            if (held && u.searchParams.get('before')) await held
            return json(answer)
        }
        if (u.pathname.startsWith('/api/')) return req.method === 'GET' ? json({ error: 'no such route' }, 404) : json({})
        const path = u.pathname === '/' ? 'index.html' : u.pathname.replace('/static/app/', '')
        try {
            const data = await readFile(new URL(path, staticRoot))
            res.writeHead(200, { 'Content-Type': mime[path.split('.').pop()] || 'application/octet-stream' })
            res.end(path === 'index.html' ? String(data).replace('</body>', `${driver}</body>`) : data)
        } catch { res.writeHead(404); res.end() }
    })
    await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve))
    const userDir = await mkdtemp(join(tmpdir(), 'harness-chat-restored-'))
    const page = spawn(chrome, [...chromeFlags, '--headless', '--disable-gpu', '--no-first-run', `--user-data-dir=${userDir}`,
        '--window-size=1280,820', '--remote-debugging-port=0', `http://127.0.0.1:${srv.address().port}/`], { stdio: 'ignore' })
    try {
        const late = setTimeout(finish, 50000, { error: 'the page did not answer' })
        const seen = await result
        clearTimeout(late)
        assert.equal(seen.error, undefined)
        assert.equal(seen.ok, true)
    } finally {
        const gone = new Promise((resolve) => page.once('exit', resolve))
        page.kill()
        await gone
        srv.closeAllConnections()
        srv.close()
        await rm(userDir, { recursive: true, force: true }).catch(() => {})
    }
})
