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
  <div class="pg-layer"></div>
</div>
<output id="result">RUNNING</output>
<script type="module">
import * as commons from '/js/commons.js'
import * as contextmenu from '/js/contextmenu.js'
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
    let rooms = [
        { id: 'lounge', title: 'Lounge' },
        { id: 'scratch', title: 'Scratch' },
    ]
    let roomMessages = {
        lounge: messages,
        scratch: [
            {
                id: 's-1',
                sender: 'deepseek',
                name: 'deepseek',
                time: baseTime + 60,
                text: 'Scratch room hello message.',
                reactions: [],
            },
        ],
    }
    const mgmtActions = []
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
            const reqRoom = u.searchParams.get('room') || 'lounge'
            const cur = rooms.find((r) => r.id === reqRoom) || rooms[0]
            const curMsgs = roomMessages[cur.id] || []
            return Response.json({
                room: { ...cur, message_count: curMsgs.length },
                rooms: rooms.map((r) => ({ ...r, message_count: (roomMessages[r.id] || []).length })),
                messages: curMsgs.map((m) => ({ ...m })),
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
            if (body.action === 'rename_room') {
                mgmtActions.push(body)
                const hit = rooms.find((r) => r.id === body.room)
                if (!hit) return Response.json({ ok: false, error: 'unknown group' }, { status: 400 })
                hit.title = body.title
                return Response.json({ ok: true, room: { ...hit }, rooms: rooms.map((r) => ({ ...r, message_count: (roomMessages[r.id] || []).length })) })
            }
            if (body.action === 'delete_room') {
                mgmtActions.push(body)
                if (body.room === 'lounge') return Response.json({ ok: false, error: 'cannot delete lounge' }, { status: 400 })
                rooms = rooms.filter((r) => r.id !== body.room)
                delete roomMessages[body.room]
                return Response.json({ ok: true, deleted: body.room, rooms: rooms.map((r) => ({ ...r, message_count: (roomMessages[r.id] || []).length })) })
            }
            if (body.action === 'delete_message') {
                mgmtActions.push(body)
                const list = roomMessages[body.room] || []
                roomMessages[body.room] = list.filter((m) => m.id !== body.message_id)
                if (body.room === 'lounge') messages = roomMessages.lounge
                return Response.json({ ok: true, deleted: body.message_id, room: body.room })
            }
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
                const list = roomMessages[body.room || 'lounge'] || messages
                const target = body.reply_to ? list.find((m) => m.id === body.reply_to) : null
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
                list.push(row)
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
    contextmenu.mount(app)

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
    roomMessages.lounge = messages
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

    // Return to room view for desktop interaction checks
    document.querySelector('[data-act="commons-file-close"]').click()
    await nextFrame()

    // 13. Text selection is enabled on Commons messages (not blocked by body user-select:none)
    const msgTextEl = document.querySelector('.cm-msg-text')
    check(msgTextEl, 'message text renders')
    const cs = getComputedStyle(msgTextEl)
    check(cs.userSelect === 'text' || cs.webkitUserSelect === 'text', 'Commons message text must be selectable, got ' + cs.userSelect)

    // 14. Right-click #lounge omits Delete group; right-click #scratch shows Rename + Copy + Delete group
    const loungeBtn = document.querySelector('.cm-room-btn[data-arg="lounge"]')
    loungeBtn.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 120 }))
    await nextFrame()
    let menuLabels = [...document.querySelectorAll('.menu [role="menuitem"]')].map((el) => el.textContent.trim())
    check(menuLabels.some((t) => t.includes('Rename')), 'lounge menu includes Rename, got ' + JSON.stringify(menuLabels))
    check(!menuLabels.some((t) => t.includes('Delete group')), 'lounge menu must omit Delete group')

    // Right-click #scratch -> Rename -> verify dialog & live DOM update
    const scratchBtn = document.querySelector('.cm-room-btn[data-arg="scratch"]')
    scratchBtn.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 150 }))
    await nextFrame()
    menuLabels = [...document.querySelectorAll('.menu [role="menuitem"]')].map((el) => el.textContent.trim())
    check(menuLabels.some((t) => t.includes('Delete group')), 'non-default room menu includes Delete group')
    const renameItem = [...document.querySelectorAll('.menu [role="menuitem"]')].find((el) => el.textContent.includes('Rename'))
    renameItem.click()
    await nextFrame()
    const askInput = document.querySelector('.pg-layer .dlg input')
    check(askInput, 'rename opens ask dialog input')
    askInput.value = 'Scratchpad'
    const askSubmit = document.querySelector('.pg-layer .dlg [data-yes]')
    check(askSubmit, 'rename dialog has submit button')
    askSubmit.click()
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(mgmtActions.some((a) => a.action === 'rename_room' && a.room === 'scratch' && a.title === 'Scratchpad'), 'rename_room POST fired')
    check(document.querySelector('.cm-room-btn[data-arg="scratch"] .cm-room-name').textContent.trim() === 'Scratchpad', 'renamed room title updated in rail')

    // Switch to #scratch, right-click it -> Delete group -> confirm -> falls back to #lounge
    document.querySelector('.cm-room-btn[data-arg="scratch"]').click()
    await new Promise((r) => setTimeout(r, 60))
    await nextFrame()
    check(document.querySelector('.cm-feed').dataset.room === 'scratch', 'switched to scratch room')
    document.querySelector('.cm-room-btn[data-arg="scratch"]').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 150 }))
    await nextFrame()
    const delRoomItem = [...document.querySelectorAll('.menu [role="menuitem"]')].find((el) => el.textContent.includes('Delete group'))
    check(delRoomItem, 'Delete group menu item present')
    delRoomItem.click()
    await nextFrame()
    const confirmDelBtn = document.querySelector('.pg-layer .dlg [data-yes]')
    check(confirmDelBtn, 'delete room opens danger confirm dialog')
    confirmDelBtn.click()
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(mgmtActions.some((a) => a.action === 'delete_room' && a.room === 'scratch'), 'delete_room POST fired')
    check(!document.querySelector('.cm-room-btn[data-arg="scratch"]'), 'deleted room removed from rail')
    check(document.querySelector('.cm-feed').dataset.room === 'lounge', 'deleting active room falls back cleanly to lounge')

    // 15. Right-click a Commons message -> Reply / Copy / Mention / Delete message -> delete removes DOM row
    const targetMsg = document.querySelector('.cm-msg[data-mid="m-40"]')
    check(targetMsg, 'target message m-40 exists')
    targetMsg.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 400, clientY: 300 }))
    await nextFrame()
    const msgMenuLabels = [...document.querySelectorAll('.menu [role="menuitem"]')].map((el) => el.textContent.trim())
    check(msgMenuLabels.some((t) => t.includes('Reply')), 'message context menu includes Reply')
    check(msgMenuLabels.some((t) => t.includes('Copy message')), 'message context menu includes Copy message')
    check(msgMenuLabels.some((t) => t.includes('Delete message')), 'message context menu includes Delete message')
    const delMsgItem = [...document.querySelectorAll('.menu [role="menuitem"]')].find((el) => el.textContent.includes('Delete message'))
    delMsgItem.click()
    await nextFrame()
    const confirmDelMsg = document.querySelector('.pg-layer .dlg [data-yes]')
    check(confirmDelMsg, 'delete message opens danger confirm dialog')
    confirmDelMsg.click()
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(mgmtActions.some((a) => a.action === 'delete_message' && a.room === 'lounge' && a.message_id === 'm-40'), 'delete_message POST fired')
    check(!document.querySelector('.cm-msg[data-mid="m-40"]'), 'deleted message removed from live DOM')

    // 16. Right-click a shared file row -> shows Open / Edit / Copy path / Delete
    const railFileBtn = document.querySelector('.cm-file-btn[data-arg="notes/plan.md"]')
    check(railFileBtn, 'shared file row exists in rail')
    railFileBtn.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 80, clientY: 220 }))
    await nextFrame()
    const fileMenuLabels = [...document.querySelectorAll('.menu [role="menuitem"]')].map((el) => el.textContent.trim())
    check(fileMenuLabels.some((t) => t.includes('Open file')) && fileMenuLabels.some((t) => t.includes('Edit file')) && fileMenuLabels.some((t) => t.includes('Delete')), 'shared file context menu renders all actions, got ' + JSON.stringify(fileMenuLabels))
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    await nextFrame()

    // 17. Multiline textarea composer: Shift+Enter does not submit; Enter submits cleanly
    const ta = document.querySelector('.cm-compose textarea.cm-input')
    check(ta, 'composer renders multiline textarea')
    const sentBefore = sentCounter
    ta.value = 'Line 1\\nLine 2'
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true }))
    await nextFrame()
    check(sentCounter === sentBefore, 'Shift+Enter does not submit')
    ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', shiftKey: false, bubbles: true, cancelable: true }))
    await new Promise((r) => setTimeout(r, 80))
    await nextFrame()
    check(sentCounter === sentBefore + 1, 'Enter submits multiline composer message')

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
        if (!/^\/(?:tokens\.css|app\.css|archive\/[a-z0-9/_.-]+|js\/[a-z0-9/_.-]+\.js|vendor\/[a-z0-9/_.-]+\.js)$/i.test(path)) {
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
