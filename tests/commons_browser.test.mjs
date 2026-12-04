// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/commons_browser.test.mjs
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

const fixture = `<!doctype html><html lang="en" data-theme="light"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<style>html,body,.app{height:100%;margin:0;}</style>
<div class="app" data-view="commons">
  <main class="pg-main"></main>
  <section class="pg-commons" aria-label="Commons"></section>
</div>
<output id="result">RUNNING</output>
<script type="module">
import * as commons from '/js/commons.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions } from '/js/ui.js'

const $ = (s) => document.querySelector(s)
const check = (cond, msg) => { if (!cond) throw new Error(msg) }
const nextFrame = () => new Promise((r) => setTimeout(r, 25))

try {
    setLanguage('en')
    const baseTime = Math.floor(Date.now() / 1000) - 3600
    let messages = Array.from({ length: 40 }, (_, i) => ({
        id: 'm-' + (i + 1),
        sender: i % 2 === 0 ? 'deepseek' : 'fable',
        name: i % 2 === 0 ? 'deepseek' : 'fable',
        time: baseTime + i * 30,
        text: 'Message #' + (i + 1) + ' — ' + 'Long enough body text to ensure the room feed has plenty of vertical scroll height for testing real browser scroll persistence and anchoring.',
        reactions: [],
    }))
    let presence = 'idle'
    let sentCounter = 0
    let sharedFile = {
        path: 'notes/plan.md',
        name: 'plan.md',
        kind: 'markdown',
        mime: 'text/markdown',
        size: 10,
        sha256: 'sha-v1',
        content: '# Plan v1',
        author: 'owner',
        author_name: 'Owner',
        updated: baseTime + 100,
    }
    const writePayloads = []

    window.fetch = async (url, opts) => {
        const u = new URL(url, location.href)
        if (u.pathname === '/api/agent/commons' && (!opts || !opts.method || opts.method === 'GET')) {
            if (u.searchParams.get('path') === sharedFile.path) {
                return Response.json({ ok: true, file: { ...sharedFile } })
            }
            return Response.json({
                room: { id: 'lounge', title: 'Lounge', message_count: messages.length },
                rooms: [{ id: 'lounge', title: 'Lounge', message_count: messages.length }],
                messages: messages.map((m) => ({ ...m })),
                members: [
                    { id: 'deepseek', name: 'deepseek', online: true, presence },
                    { id: 'fable', name: 'fable', online: true, presence: '' },
                ],
                files: [{ path: sharedFile.path, name: sharedFile.name, size: sharedFile.size, updated: sharedFile.updated, kind: sharedFile.kind, author: sharedFile.author, author_name: sharedFile.author_name }],
                policy: 'do',
            })
        }
        if (u.pathname === '/api/agent/commons' && opts && opts.method === 'POST') {
            const body = JSON.parse(opts.body || '{}')
            if (body.action === 'write_file') {
                writePayloads.push(body)
                if (!body.expected_sha || body.expected_sha !== sharedFile.sha256) {
                    return Response.json({
                        ok: false,
                        error: 'conflict',
                        reason: body.expected_sha ? 'sha_mismatch' : 'expected_sha_required',
                        path: body.path,
                        expected_sha: body.expected_sha || '',
                        current_sha: sharedFile.sha256,
                        size: sharedFile.size,
                        hint: 'Pass expected_sha from read_file to overwrite an existing file, or set append=true to append.',
                    })
                }
                sharedFile = { ...sharedFile, content: body.content, size: body.content.length, sha256: 'sha-v2' }
                return Response.json({ ok: true, file: { ...sharedFile }, files: [{ ...sharedFile }] })
            }
            if (body.action === 'send') {
                sentCounter += 1
                const target = body.reply_to ? messages.find((m) => m.id === body.reply_to) : null
                const row = {
                    id: 'm-sent-' + sentCounter,
                    sender: 'owner',
                    name: 'Owner',
                    from_owner: true,
                    time: baseTime + 5000 + sentCounter,
                    text: body.text,
                    reactions: [],
                }
                if (target) {
                    row.reply_to = target.id
                    row.reply_preview = { id: target.id, sender: target.sender, name: target.name, excerpt: target.text.slice(0, 80) }
                }
                messages.push(row)
                return Response.json({ ok: true, data: { id: row.id } })
            }
            return Response.json({ ok: true, data: {} })
        }
        return Response.json({})
    }

    const app = {
        view: 'commons',
        identity: { id: 'deepseek', name: 'deepseek', avatar_preset: 'ghost-cyan' },
        identities: [
            { id: 'deepseek', name: 'deepseek', avatar_preset: 'ghost-cyan' },
            { id: 'fable', name: 'fable', avatar_preset: 'ghost-peach' },
        ],
    }

    commons.actions(app)
    wireActions(document.body)

    // 1. Initial open lands at bottom and hides jump-to-latest button
    await commons.open(app)
    await nextFrame()
    const feed = $('.cm-feed')
    const latestBtn = $('.cm-latest')
    check(feed && feed.scrollHeight > feed.clientHeight + 400, 'feed overflows vertically')
    const initialDist = feed.scrollHeight - feed.scrollTop - feed.clientHeight
    check(initialDist < 48, 'initial open starts at latest bottom, got dist=' + initialDist)
    check(latestBtn && latestBtn.hidden === true, 'jump-to-latest hidden while at bottom')

    // 2. Scroll up to middle -> jump-to-latest button becomes visible (not marked .new)
    const targetTop = Math.round((feed.scrollHeight - feed.clientHeight) * 0.4)
    feed.scrollTop = targetTop
    feed.dispatchEvent(new Event('scroll'))
    await nextFrame()
    check(latestBtn.hidden === false, 'jump-to-latest visible after scrolling up')
    check(!latestBtn.classList.contains('new'), 'not marked new before new messages arrive')
    check(latestBtn.textContent.includes('Jump to latest'), 'shows Jump to latest label')
    const btnRect = latestBtn.getBoundingClientRect()
    const dockRect = $('.cm-compose-dock').getBoundingClientRect()
    check(btnRect.height > 16 && btnRect.bottom <= dockRect.top + 2, 'floating button positioned cleanly above composer')

    // 3. Background poll updates presence only -> feed DOM preserved, zero jump to top
    presence = 'working on checks (17/17)'
    await commons.refresh(app)
    await nextFrame()
    check($('.cm-feed') === feed, 'presence poll keeps .cm-feed element intact')
    check(Math.abs(feed.scrollTop - targetTop) <= 2, 'presence poll preserves scrollTop=' + feed.scrollTop + ' vs ' + targetTop)

    // 4. Background poll adds a new message while scrolled up -> stays anchored, marks .new
    const anchorEl = [...feed.children].find((el) => el.getBoundingClientRect().bottom > feed.getBoundingClientRect().top)
    const anchorMid = anchorEl.dataset.mid
    const anchorTopBefore = anchorEl.getBoundingClientRect().top
    messages.push({
        id: 'm-41',
        sender: 'fable',
        name: 'fable',
        time: baseTime + 3000,
        text: 'Brand new incoming message while owner is reading history.',
        reactions: [],
    })
    await commons.refresh(app)
    await nextFrame()
    const anchorAfterAppend = feed.querySelector('[data-mid="' + anchorMid + '"]')
    check(Math.abs(anchorAfterAppend.getBoundingClientRect().top - anchorTopBefore) <= 2, 'new message keeps reading anchor motionless')
    check(latestBtn.hidden === false && latestBtn.classList.contains('new'), 'button highlights .new on incoming message')
    check(latestBtn.textContent.includes('New messages'), 'label switches to New messages')

    // 5. Sliding-window top trim (oldest message dropped while newest appended) keeps reading anchor motionless
    messages = messages.slice(2)
    messages.push({
        id: 'm-42',
        sender: 'deepseek',
        name: 'deepseek',
        time: baseTime + 3100,
        text: 'Another message after sliding-window trim.',
        reactions: [],
    })
    await commons.refresh(app)
    await nextFrame()
    const anchorAfterTrim = feed.querySelector('[data-mid="' + anchorMid + '"]')
    check(anchorAfterTrim && Math.abs(anchorAfterTrim.getBoundingClientRect().top - anchorTopBefore) <= 2, 'sliding-window trim preserves reading anchor')
    check(feed.scrollTop > 100, 'never jumped to top after sliding-window trim')

    // 6. Switching away to Chat (display:none resets Chromium scrollTop to 0) and back restores reading position
    const appEl = $('.app')
    appEl.dataset.view = 'chat'
    await nextFrame()
    appEl.dataset.view = 'commons'
    await commons.open(app)
    await nextFrame()
    const anchorAfterViewSwitch = $('.cm-feed [data-mid="' + anchorMid + '"]')
    check(anchorAfterViewSwitch && Math.abs(anchorAfterViewSwitch.getBoundingClientRect().top - anchorTopBefore) <= 2, 'returning from hidden view restores reading position instead of scrollTop=0')
    check(!$('.cm-latest').hidden, 'jump-to-latest stays visible after returning to scrolled-up room')

    // 7. Clicking Jump-to-latest returns to bottom and hides the button
    $('.cm-latest').click()
    await nextFrame()
    const distAfterJump = $('.cm-feed').scrollHeight - $('.cm-feed').scrollTop - $('.cm-feed').clientHeight
    check(distAfterJump < 48, 'clicking Jump to latest reaches bottom, got dist=' + distAfterJump)
    check($('.cm-latest').hidden === true, 'button hides after jumping to latest')

    // 8. Switching away while following bottom and returning stays pinned at bottom (never resets to 0)
    appEl.dataset.view = 'chat'
    await nextFrame()
    appEl.dataset.view = 'commons'
    await commons.open(app)
    await nextFrame()
    const distAfterFollowReturn = $('.cm-feed').scrollHeight - $('.cm-feed').scrollTop - $('.cm-feed').clientHeight
    check(distAfterFollowReturn < 48, 'returning while following stays at bottom, got dist=' + distAfterFollowReturn)
    check($('.cm-latest').hidden === true, 'button stays hidden when returning at bottom')

    // 9. Sending a message while scrolled up snaps back to latest
    $('.cm-feed').scrollTop = 120
    $('.cm-feed').dispatchEvent(new Event('scroll'))
    await nextFrame()
    check(!$('.cm-latest').hidden, 'button visible before sending')
    const inp = $('.cm-compose .cm-input')
    inp.value = 'Hello everyone!'
    $('.cm-compose').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    const distAfterSend = $('.cm-feed').scrollHeight - $('.cm-feed').scrollTop - $('.cm-feed').clientHeight
    check(distAfterSend < 48, 'sending message scrolls back to bottom, got dist=' + distAfterSend)
    check($('.cm-latest').hidden === true, 'button hides after sending')

    // 10. Verify dark theme renders button visibly when scrolled up
    document.documentElement.dataset.theme = 'dark'
    commons.draw(app, { force: true })
    await nextFrame()
    const darkFeed = $('.cm-feed')
    darkFeed.scrollTop = 200
    darkFeed.dispatchEvent(new Event('scroll'))
    await nextFrame()
    const darkBtn = $('.cm-latest')
    check(darkBtn && !darkBtn.hidden && darkBtn.getBoundingClientRect().width > 60, 'dark theme jump-to-latest button renders visibly')

    // 11. Click Reply on a message -> composer reply bar appears -> send passes reply_to -> quote bar renders and jumps
    const replyBtn = document.querySelector('[data-mid="m-39"] [data-act="commons-reply"]')
    check(replyBtn, 'reply button exists on message')
    replyBtn.click()
    await nextFrame()
    const replyBar = $('.cm-reply-bar')
    check(replyBar && replyBar.textContent.includes('deepseek'), 'reply bar displays target author')
    const replyInput = $('.cm-compose .cm-input')
    replyInput.value = 'Structured reply test!'
    $('.cm-compose').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(!$('.cm-reply-bar'), 'reply bar clears after sending')
    const quoteRef = $('.cm-reply-ref[data-mid="m-39"]')
    check(quoteRef && quoteRef.textContent.includes('deepseek'), 'sent reply renders clickable quote reference')
    quoteRef.click()
    await nextFrame()
    check(document.querySelector('[data-mid="m-39"]').classList.contains('cm-msg-flash'), 'clicking quote ref flashes target message')

    // 12. Editing and saving an existing shared file sends expected_sha and handles CAS conflict cleanly
    const fileBtn = document.querySelector('[data-act="commons-file-open"][data-arg="notes/plan.md"]')
    check(fileBtn, 'shared file button renders in rail')
    fileBtn.click()
    await new Promise((r) => setTimeout(r, 60))
    await nextFrame()
    const editBtn = document.querySelector('[data-act="commons-file-toggle-edit"]')
    check(editBtn, 'edit button renders for opened shared file')
    editBtn.click()
    await nextFrame()
    const editor = document.querySelector('[data-file-editor]')
    check(editor, 'file editor textarea renders')
    // Simulate concurrent modification -> save receives conflict and keeps editor open!
    sharedFile.sha256 = 'sha-changed-concurrently'
    editor.value = '# Plan stale edit'
    document.querySelector('[data-act="commons-file-save"]').click()
    await new Promise((r) => setTimeout(r, 60))
    await nextFrame()
    check(writePayloads.length === 1 && writePayloads[0].expected_sha === 'sha-v1', 'file save sent expected_sha from loaded file')
    check(document.querySelector('[data-file-editor]'), 'CAS conflict keeps file editor open instead of pretending saved')
    // Restore matching sha -> save succeeds and closes editor cleanly!
    sharedFile.sha256 = 'sha-v1'
    editor.value = '# Plan v2'
    document.querySelector('[data-act="commons-file-save"]').click()
    await new Promise((r) => setTimeout(r, 60))
    await nextFrame()
    check(writePayloads.length === 2 && writePayloads[1].expected_sha === 'sha-v1', 'retry save sent matching expected_sha')
    check(!document.querySelector('[data-file-editor]') && sharedFile.content === '# Plan v2', 'matching expected_sha saved cleanly and closed editor')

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

test('commons preserves scroll across polls/view switches and provides Jump-to-latest in Chromium', { skip: !chrome && 'Set HARNESS_TEST_CHROME to an installed Chromium executable' }, async () => {
    const profile = await mkdtemp(join(tmpdir(), 'harness-commons-'))
    const server = createServer(async (req, res) => {
        const path = new URL(req.url, 'http://localhost').pathname
        if (path === '/') return res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(fixture)
        if (!/^\/(?:tokens\.css|app\.css|archive\/[a-z0-9/_.-]+|js\/[a-z0-9_.-]+\.js|vendor\/[a-z0-9_.-]+\.js)$/i.test(path)) {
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
                '--lang=en',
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
