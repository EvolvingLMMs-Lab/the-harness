// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/calendar_browser.test.mjs
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readFile, mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

const chrome = process.env.HARNESS_TEST_CHROME
// An outer process sandbox can prevent Chromium from starting its own nested sandbox.
const chromeFlags = process.env.HARNESS_TEST_CHROME_OUTER_SANDBOX === '1' ? ['--no-sandbox', '--disable-breakpad'] : []
const staticRoot = new URL('../packages/app/ui/static/', import.meta.url)
const fixture = `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/archive/archive.css">
<link rel="stylesheet" href="/tokens.css">
<link rel="stylesheet" href="/app.css">
<link rel="stylesheet" href="/unified_shell.css">
<div class="app" data-view="calendar" data-unified-page="calendar"><div class="pc"></div></div><output id="result">RUNNING</output>
<script type="module">
import * as calendar from '/js/calendar.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions } from '/js/ui.js'
import * as keys from '/js/keys.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (condition, message) => { if (!condition) throw new Error(message) }
const press = (key) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
const waitFor = async (selector) => {
    for (let i = 0; i < 100; i++) { if ($(selector)) return $(selector); await new Promise((resolve) => setTimeout(resolve, 15)) }
    throw new Error('Not found: ' + selector)
}
try {
    setLanguage('en')
    const now = new Date(), time = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 8, 30).getTime() / 1000
    const entries = Array.from({ length: 16 }, (_, i) => ({ id: 'log-' + i, title: 'Activity ' + i, who: 'own', start: time + i * 60, end: time + (i + 1) * 60, outcome: 'done' }))
    entries.push({ id: 'log-alert', title: 'Needs approval', who: 'own', start: time + 8 * 60, end: time + 32 * 60, outcome: 'waiting' })
    entries.push({ id: 'log-alone', title: 'Uncrowded reminder', who: 'own', start: time + 3 * 3600, end: time + 4 * 3600, outcome: 'done' })
    entries.push({ id: 'live-run1', title: 'Building proofs', who: 'own', kind: 'turn', start: time + 5 * 3600, end: time + 6 * 3600, has_end: true, outcome: 'pending', live: true, place: 'sihan-machine' })
    window.fetch = async (url) => {
        const u = new URL(url, location.href)
        const found = entries.filter((e) => e.title === 'Activity 15').map((e) => ({ ...e, id: 'log-42' }))
        return Response.json(u.pathname.endsWith('/usage') ? {} : { entries: u.searchParams.has('q') ? found : entries })
    }
    const app = { view: 'calendar', identity: { id: 'fixture', name: 'Fixture' }, identities: [{ id: 'fixture', name: 'Fixture' }] }
    calendar.actions(app, { blocked: () => false })
    keys.onEscape(55, calendar.escape)
    keys.start({ blocked: () => false })
    wireActions(document.body)
    await calendar.open(app)
    for (const theme of ['light', 'dark']) {
        document.documentElement.dataset.theme = theme
        const title = $('.pc-head').getBoundingClientRect()
        const stage = $('.pc-body').getBoundingClientRect()
        check(title.height > 0 && stage.height > 0 && stage.top === title.bottom,
            theme + ': calendar stage starts directly below its title bar')
    }
    const block = await waitFor('.pc-group')
    check($$('.pc-group').length === 1, 'one block for the burst')
    check(block.getBoundingClientRect().height >= 24, 'block has a usable click target')
    check($('[data-key*="log-alone"]'), 'unrelated reminder remains visible')
    const liveEl = $('[data-key*="live-run1"]')
    check(liveEl && liveEl.classList.contains('live') && liveEl.querySelector('.oc.pending'), 'live running turn renders with live state and pending indicator')
    check(liveEl.textContent.includes('now'), 'live running turn shows open-ended now span')
    liveEl.dispatchEvent(new PointerEvent('pointerdown', { button: 0, pointerId: 1, bubbles: true }))
    liveEl.dispatchEvent(new PointerEvent('pointerup', { button: 0, pointerId: 1, bubbles: true }))
    const livePop = $('.pc-pop.card')
    check(livePop && livePop.textContent.includes('in progress') && livePop.textContent.includes('now'), 'live running card shows in-progress status')
    press('Escape')
    block.click()
    const pop = $('.pc-group-pop')
    check(pop && block.getAttribute('aria-expanded') === 'true', 'click opens list and expands block')
    const rows = $$('.pc-group-list button')
    check(rows.length === 17 && rows[0].textContent.includes('Needs approval'), 'pending item leads the complete list')
    rows[0].focus()
    press('ArrowDown')
    check(document.activeElement === rows[1], 'arrows move between rows')
    const list = $('.pc-group-list')
    list.scrollTop = list.scrollHeight
    const scroll = list.scrollTop
    check(scroll > 0, 'the long list scrolls')
    rows.at(-1).click()
    check($('.pc-group-pop') === pop && pop.getAttribute('aria-label') === 'Activity 15', 'details replace the contents of the same popover')
    press('Escape')
    check($('.pc-group-list').scrollTop === scroll && document.activeElement.dataset.row === '16', 'Escape restores list scroll and row focus')
    press('Escape')
    check(!$('.pc-group-pop') && document.activeElement === block, 'second Escape restores block focus')
    check(block.getAttribute('aria-expanded') === 'false', 'collapsed state is exposed')
    const find = $('.pc-find')
    find.value = 'Activity 15'
    find.dispatchEvent(new Event('input', { bubbles: true }))
    const hit = await waitFor('[data-act="cal-hit"]')
    hit.click()
    await waitFor('.pc-group-pop [data-back]')
    check($('.v-day') && $('.pc-group-pop').getAttribute('aria-label') === 'Activity 15', 'search directly opens grouped event details in day view')
    $('[data-back]').click()
    check($$('.pc-group-list button').length === 16, 'day view keeps the pending item outside the group')
    $('#result').textContent = 'PASS'
} catch (err) { $('#result').textContent = 'FAIL: ' + err.message }
</script>`

const identitiesFixture = (afterSearch) => `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/app.css">
<link rel="stylesheet" href="/unified_shell.css">
<div class="app" data-view="calendar" data-unified-page="calendar"><div class="pc"></div><div class="pg-layer"></div></div>
<output id="result">RUNNING</output>
<script type="module">
import * as calendar from '/js/calendar.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions } from '/js/ui.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (condition, message) => { if (!condition) throw new Error(message) }
const settle = () => new Promise((resolve) => setTimeout(resolve, 50))
const press = (key) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
const select = async (name, selector = '.pc-agent-slot button') => {
    check($(selector)?.getClientRects().length, 'missing calendar picker ' + selector)
    $(selector).click()
    const item = $$('.menu button, .us-agent-opt').find((b) => b.querySelector('b, .us-ap-name')?.textContent === name)
    check(item, 'missing option ' + name)
    item.click()
    await settle()
}
const schedules = async () => {
    if ($('.pc-views-sel').getClientRects().length) return select('Schedule', '.pc-views-sel')
    $('[data-act="cal-view"][data-arg="schedule"]').click()
    await settle()
}
try {
    setLanguage('en')
    const identities = [{ id: 'a', name: 'Alpha' }, { id: 'b', name: 'Beta' }, { id: 'c', name: 'Retired', moved: true }]
    const app = { view: 'calendar', identity: identities[0], identities }
    const reads = [], writes = [], changed = {}
    const start = new Date().setHours(10, 0, 0, 0) / 1000
    // Calendar ids and chat ids are only unique within one identity.
    const listed = (id) => [{
        id: 'c1', title: changed[id] || 'Review', kind: 'task', planned: true, by: 'owner', chat: 'main',
        start, end: start + 1800, first: start, note: 'notes for ' + id,
    }]
    let delayBeta = false, releaseBeta, failBeta = false
    window.fetch = async (url, init = {}) => {
        const u = new URL(url, location.href)
        if (init.method === 'POST') {
            const said = JSON.parse(init.body)
            writes.push(said)
            if (said.action === 'update') changed[said.identity] = said.title ?? changed[said.identity]
            return Response.json({ entries: listed(said.identity), result: { id: said.id || 'c2' } })
        }
        if (u.pathname !== '/api/agent/calendar') return Response.json({})
        const id = u.searchParams.get('identity')
        reads.push(id)
        if (id === 'b' && failBeta) return Response.json({ error: 'offline' }, { status: 500 })
        if (id === 'b' && delayBeta) await new Promise((resolve) => { releaseBeta = resolve })
        return Response.json({ paused_own: false, entries: listed(id) })
    }
    calendar.actions(app, { blocked: () => false })
    wireActions(document.body)
    await calendar.open(app)
    check($('.pc-agent-slot button') && reads.join() === 'a', 'start on the active identity only')
    await schedules()
    check($('[data-sched="edit"]') && $('[data-sched="delete"]'), 'default calendar is editable')
    await select('All')
    const titles = () => $$('.sched-main b').map((b) => b.textContent)
    check(titles().length === 2 && ['Alpha', 'Beta'].every((s) => titles().some((t) => t.includes(s))), 'two labeled schedules survive matching ids and times')
    check(!reads.includes('c'), 'retired calendars are never read')
    check($$('[data-sched="edit"]').length === 2 && $$('[data-sched="delete"]').length === 2, 'the entries of all of them can be changed')
    check($('.pc-create').getClientRects().length, 'Create stays')
    $('.pc-create').click()
    check($('.dlg [data-partner]')?.textContent.includes('Alpha'), 'a new entry is for the partner in use unless another is chosen')
    $('.dlg [data-no]').click()
    const find = $('.pc-find')
    find.value = 'Review'
    find.dispatchEvent(new Event('input', { bubbles: true }))
    for (let i = 0; i < 20 && !$('.pc-found'); i++) await settle()
    const hits = $$('.pc-found .hit')
    check(hits.length === 2, 'search includes both calendars')
    ${afterSearch}
    check(!writes.length && app.identity.id === 'a', 'viewing calendars leaves the active identity untouched')
    $('#result').textContent = 'PASS'
} catch (err) { $('#result').textContent = 'FAIL: ' + err.message }
</script>`

// Serves `page` with the app's styles and modules and returns what it wrote into #result.
async function inChromium(page) {
    const profile = await mkdtemp(join(tmpdir(), 'harness-calendar-'))
    const server = createServer(async (req, res) => {
        const path = new URL(req.url, 'http://localhost').pathname
        if (path === '/') return res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(page)
        const type = ['/app.css', '/unified_shell.css', '/tokens.css', '/archive/archive.css'].includes(path) ? 'text/css'
            : /^\/archive\/fonts\/[a-z0-9-]+\.ttf$/.test(path) ? 'font/ttf'
            : /^\/js\/[a-z0-9_-]+\.js$/.test(path) ? 'text/javascript' : null
        if (!type) return res.writeHead(404).end()
        try {
            const data = await readFile(new URL(path.slice(1), staticRoot))
            res.writeHead(200, { 'Content-Type': type }).end(data)
        } catch { res.writeHead(404).end() }
    })
    try {
        await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
        const result = await new Promise((resolve, reject) => {
            let stdout = '', stderr = ''
            const child = spawn(chrome, [...chromeFlags, '--headless', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--lang=en', '--window-size=1280,900', '--dump-dom', '--virtual-time-budget=5000', '--user-data-dir=' + profile, 'http://127.0.0.1:' + server.address().port], { signal: AbortSignal.timeout(25000) })
            child.stdout.on('data', (s) => { stdout += s })
            child.stderr.on('data', (s) => { stderr += s })
            child.on('error', reject)
            child.on('close', (code) => resolve({ code, stdout, stderr }))
        })
        assert.equal(result.code, 0, result.stderr)
        const state = /<output id="result">(.*?)<\/output>/.exec(result.stdout)?.[1]
        assert.notEqual(state, undefined, result.stderr)
        return state
    } finally {
        server.closeAllConnections()
        await new Promise((resolve) => server.close(resolve))
        await rm(profile, { recursive: true, force: true, maxRetries: 3 })
    }
}

const skip = !chrome && 'Set HARNESS_TEST_CHROME to an installed Chromium executable'

test('calendar burst opens a navigable list and searchable details in Chromium', { skip }, async () => {
    assert.equal(await inChromium(fixture), 'PASS')
})

test('calendar filters overlapping schedules by identity without switching, and changes an entry where it is', { skip }, async () => {
    const page = identitiesFixture(`
        hits.find((hit) => hit.textContent.includes('Beta')).click()
        await settle()
        check($('.pc-pop.card')?.textContent.includes('notes for b'), 'open the matching identity despite identical id and start')
        check(['chat', 'edit', 'delete'].every((what) => $('.pc-pop [data-' + what + ']')), 'the entry of another partner can be edited, deleted and opened')
        $('.pc-pop [data-edit]').click()
        $('.dlg [data-t]').value = 'Reviewed'
        $('.dlg [data-default]').click()
        await settle()
        check(writes.length === 1 && writes[0].identity === 'b' && writes[0].id === 'c1' && writes[0].title === 'Reviewed' && !('at' in writes[0]), 'the change goes to the calendar the entry is in, and says only what changed')
        writes.length = 0
        await schedules()
        check(titles().sort().join() === 'Review · Alpha,Reviewed · Beta', 'only the entry of that partner changed')
        await select('Beta')
        check(titles().join() === 'Reviewed' && $('[data-sched="edit"]') && $('[data-sched="delete"]'), 'the calendar of another partner can be changed')
        check($('.pc-create').getClientRects().length, 'Create stays for another partner')
        delayBeta = true
        const stale = calendar.load()
        await settle()
        await select('Alpha')
        releaseBeta()
        await stale
        await settle()
        check(titles().join() === 'Review', 'the calendar of the partner in use again')
        check($('.sched-row').textContent.includes('notes for a'), 'a late response cannot overwrite the active entry')
    `)
    assert.equal(await inChromium(page), 'PASS')
})

// An entry of every day since ten days ago, half an hour long: each of its times is that one entry.
const repeatedFixture = `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/app.css">
<link rel="stylesheet" href="/unified_shell.css">
<div class="app" data-view="calendar" data-unified-page="calendar"><div class="pc"></div><div class="pg-layer"></div></div>
<output id="result">RUNNING</output>
<script type="module">
import * as calendar from '/js/calendar.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions } from '/js/ui.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (condition, message) => { if (!condition) throw new Error(message) }
const settle = () => new Promise((resolve) => setTimeout(resolve, 50))
try {
    setLanguage('en')
    const identity = { id: 'a', name: 'Alpha' }, writes = []
    const at = (days) => { const d = new Date(); d.setDate(d.getDate() + days); return d.setHours(7, 0, 0, 0) / 1000 }
    const first = at(-10)
    const entries = [1, 2, 3].map((days) => ({ id: 'c1', title: 'Run', kind: 'task', repeat: 'daily', planned: true, by: 'owner', chat: 'main', note: '', has_end: true, first, start: at(days), end: at(days) + 1800 }))
    window.fetch = async (url, init = {}) => {
        if (init.method === 'POST') { writes.push(JSON.parse(init.body)); return Response.json({ entries, result: { id: 'c1', repeat: 'daily' } }) }
        return Response.json(new URL(url, location.href).pathname === '/api/agent/calendar' ? { entries } : {})
    }
    const app = { view: 'calendar', identity, identities: [identity] }
    calendar.actions(app, { blocked: () => false })
    wireActions(document.body)
    await calendar.open(app)
    await calendar.locate({ ...entries[1], identity: 'a' })
    $('.pc-pop [data-edit]').click()
    const end = $('.dlg [data-e]')
    end.value = end.value.replace('07:30', '08:00')
    $('.dlg [data-default]').click()
    await settle()
    // the host counts how long it is from the entry's own time, unless it is given another one
    const { until, at: moved } = writes[0]
    check(until - (moved ?? first) === 3600, 'a later one made an hour long gives an entry that lasts, in hours: ' + (until - (moved ?? first)) / 3600)
    $('.pc-ev').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 200, clientY: 200 }))
    check($$('.menu button').map((b) => b.textContent.trim()).join() === 'Open,Edit,Delete', 'its menu')
    $('#result').textContent = 'PASS'
} catch (err) { $('#result').textContent = 'FAIL: ' + err.message }
</script>`

test('changing the end of an entry that repeats changes how long each of its times is', { skip }, async () => {
    assert.equal(await inChromium(repeatedFixture), 'PASS')
})

test('all-identities search follows membership changes without a new query', { skip }, async () => {
    const page = identitiesFixture(`
        app.identities = [identities[0], { ...identities[1], moved: true }, { id: 'c', name: 'Gamma' }]
        await calendar.load()
        await settle()
        const names = $$('.pc-found .hit').map(hit => hit.textContent)
        check(names.length === 2 && names.some(t => t.includes('Alpha')) && names.some(t => t.includes('Gamma'))
            && !names.some(t => t.includes('Beta')), 'search drops retired Beta and includes newly available Gamma')
    `)
    assert.equal(await inChromium(page), 'PASS')
})

test('retry recovers a failed calendar refresh while searching all identities', { skip }, async () => {
    const page = identitiesFixture(`
        failBeta = true
        await calendar.load()
        const retry = $('.st-problem [data-act="cal-refresh"]')
        check(retry, 'failed calendar refresh offers a retry')
        failBeta = false
        retry.click()
        await settle()
        check(find.value === 'Review' && $$('.pc-found .hit').length === 2, 'retry restores the current search')
    `)
    assert.equal(await inChromium(page), 'PASS')
})
