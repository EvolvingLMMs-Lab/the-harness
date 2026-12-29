// HARNESS_TEST_CHROME=/path/to/chrome node --test tests/calendar_browser.test.mjs
import assert from 'node:assert/strict'
import test from 'node:test'
import { inChromium, skip } from './chromium_page.mjs'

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
    const app = { view: 'calendar', identity: { id: 'fixture', name: 'Fixture' }, doingText: () => '', identities: [{ id: 'fixture', name: 'Fixture' }] }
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
    const app = { view: 'calendar', identity: identities[0], doingText: () => '', identities }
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

// An entry of every day since ten days ago, half an hour long: each of its times is that one entry, and the host gives those of the stretch it is asked for. `now`: the local time it is in the page when it opens.
const repeatedFixture = (steps, now = '') => `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/app.css">
<link rel="stylesheet" href="/unified_shell.css">
<div class="app" data-view="calendar" data-unified-page="calendar"><div class="pc"></div><div class="pg-layer"></div></div>
<output id="result">RUNNING</output>
<script>
if ('${now}') {
    const Real = Date, ahead = new Real('${now}') - Real.now()
    window.Date = class extends Real { constructor(...given) { if (given.length) super(...given); else super(Date.now()) } static now() { return Real.now() + ahead } }
}
</script>
<script type="module">
import * as calendar from '/js/calendar.js'
import { setLanguage } from '/js/i18n.js'
import { wireActions } from '/js/ui.js'
import * as keys from '/js/keys.js'
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const check = (condition, message) => { if (!condition) throw new Error(message) }
const settle = () => new Promise((resolve) => setTimeout(resolve, 50))
const waitFor = async (selector) => {
    for (let i = 0; i < 20; i++) { if ($(selector)) return $(selector); await settle() }
    throw new Error('Not found: ' + selector)
}
try {
    setLanguage('en')
    const identity = { id: 'a', name: 'Alpha' }, writes = []
    const at = (days) => { const d = new Date(); d.setDate(d.getDate() + days); return d.setHours(7, 0, 0, 0) / 1000 }
    const first = at(-10)
    const entry = { id: 'c1', title: 'Run', kind: 'task', repeat: 'daily', planned: true, by: 'owner', chat: 'main', note: '', has_end: true }
    const entries = Array.from({ length: 60 }, (_, n) => ({ ...entry, first, start: at(n - 10), end: at(n - 10) + 1800 }))
    let given = []
    const within = (from, to) => { given = entries.filter((e) => e.end > new Date(from) / 1000 && e.start < new Date(to) / 1000); return given }
    window.fetch = async (url, init = {}) => {
        if (init.method === 'POST') { const said = JSON.parse(init.body); writes.push(said); return Response.json({ entries: within(said.from, said.to), result: { id: 'c1', repeat: 'daily' } }) }
        const { pathname, searchParams } = new URL(url, location.href)
        return Response.json(pathname === '/api/agent/calendar' ? { entries: searchParams.has('q') ? entries.slice(0, 1) : within(searchParams.get('from'), searchParams.get('to')) } : {})
    }
    const app = { view: 'calendar', identity, doingText: () => '', identities: [identity] }
    calendar.actions(app, { blocked: () => false })
    wireActions(document.body)
    await calendar.open(app)
    ${steps}
    $('#result').textContent = 'PASS'
} catch (err) { $('#result').textContent = 'FAIL: ' + err.message }
</script>`

test('changing the end of an entry that repeats changes how long each of its times is', { skip }, async () => {
    const page = repeatedFixture(`
        await calendar.locate({ ...entries[12], identity: 'a' })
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
    `)
    assert.equal(await inChromium(page), 'PASS')
})

test('every view shows each time of an entry that repeats', { skip }, async () => {
    const page = repeatedFixture(`
        for (const view of ['day', 'week', 'month', 'schedule']) {
            $('[data-act="cal-view"][data-arg="' + view + '"]').click()
            await settle()
            const shown = $$('.pc-body [data-key]').map((node) => node.dataset.key)
            check(given.length && shown.join() === given.map((e) => 'a|c1|' + e.start).join(), view + ' shows ' + shown.length + ' of ' + given.length)
        }
        check(given.length === 28, 'the schedule goes on for four weeks: ' + given.length)
    `)
    assert.equal(await inChromium(page), 'PASS')
})

test('deleting an entry that repeats asks once and says that all of it goes, wherever it is asked for', { skip }, async () => {
    const page = repeatedFixture(`
        const shown = () => $('.pc-body [data-key$="' + at(1) + '"]')
        const item = (name) => $$('.menu button').find((b) => b.textContent.trim() === name)
        const press = (key) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }))
        const card = () => { shown().focus(); press('Enter'); return $('.pc-pop') }
        const ways = {
            menu: () => { shown().dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 200, clientY: 200 })); item('Delete').click() },
            card: () => card().querySelector('[data-delete]').click(),
            'key on the card': () => { card(); press('Delete') },
            'key on the entry': () => { shown().focus(); press('Delete') },
            schedule: () => { const button = shown().querySelector('[data-sched="delete"]'); button.focus(); button.click() },
        }
        for (const [way, ask] of Object.entries(ways)) {
            $('[data-act="cal-view"][data-arg="' + (way === 'schedule' ? 'schedule' : 'month') + '"]').click()
            await settle()
            for (const sure of [false, true]) {
                writes.length = 0
                ask()
                await settle()
                check($('.dlg h5')?.textContent === 'Delete all occurrences of “Run”?' && $('.dlg .say').textContent === 'It cannot be deleted for one occurrence only.', way + ' asks and names it')
                check(document.activeElement === $('.dlg [data-no]') && $('.dlg [data-yes]').textContent === 'Delete all', way + ' starts on Cancel')
                check(!$('.pc-pop') && !writes.length, way + ' has done nothing yet')
                $(sure ? '.dlg [data-yes]' : '.dlg [data-no]').click()
                await settle()
                check(!$('.dlg'), way + ' asks once')
                if (!sure) check(!writes.length && (way === 'menu' || shown().contains(document.activeElement)), way + ': no leaves it, and the keyboard where it was')
            }
            check(writes.length === 1 && writes[0].action === 'remove' && writes[0].id === 'c1', way + ' deletes the entry')
            check($('.toast button')?.textContent.includes('Undo'), way + ' can be undone')
        }
        // one that does not repeat goes at once, as before
        entries.forEach((e) => { e.repeat = null })
        writes.length = 0
        await calendar.load()
        ways.schedule()
        await settle()
        check(!$('.dlg') && writes.length === 1 && writes[0].action === 'remove' && $('.toast button')?.textContent.includes('Undo'), 'one that does not repeat is deleted without a question')
    `)
    assert.equal(await inChromium(page), 'PASS')
})

test('where there is no room for the search field, a button opens it', { skip }, async () => {
    const page = repeatedFixture(`
        const find = $('.pc-find'), head = $('.pc-head'), there = (node) => !!node?.getClientRects().length
        const press = (key) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }))
        keys.onEscape(55, calendar.escape)
        keys.start({ blocked: () => false })
        const wide = head.clientWidth
        check(there(find) && find.offsetWidth >= 120 && !there($('.pc-find-open')), 'with room it is a field: ' + wide)
        $('.app').style.width = '600px'
        await settle()
        const open = [...head.querySelectorAll('button')].find((b) => there(b) && b.getAttribute('aria-label') === 'Search calendar')
        check(!there(find) && open?.querySelector('svg'), 'without, a button with an icon and a name: ' + head.clientWidth)
        const title = $('.pc-head h2')
        for (const [way, start] of Object.entries({ button: () => { open.focus(); open.click() }, key: () => { open.blur(); press('/') } })) {
            start()
            check(there(find) && document.activeElement === find && !there(open) && find.offsetWidth >= 120, way + ' opens the field, which has the keyboard')
            press('Escape')
            check(!there(find) && document.activeElement === open && there(title), way + ': Escape closes it, and the button has the keyboard')
        }
        open.click()
        find.blur()
        check(!there(find) && there(open), 'left empty it is a button again')
        open.click()
        find.value = 'Run'
        find.dispatchEvent(new Event('input', { bubbles: true }))
        find.blur()
        await waitFor('.pc-found .hit')
        check(there(find) && find.value === 'Run', 'it stays while something is searched for')
        find.focus()
        press('Escape')
        check(!there(find) && there(open) && !$('.pc-found'), 'Escape ends the search')
    `)
    assert.equal(await inChromium(page), 'PASS')
})

// New York, wherever this runs: at 02:00 on 14 March 2027 it is 03:00, and at 02:00 on 7 November 2027 it is 01:00 again.
for (const now of ['2027-03-14T04:20', '2027-11-07T15:20']) test('on the days the clocks change, a day is drawn, and changed, by its clock: now ' + now, { skip }, async (t) => {
    const before = process.env.TZ
    process.env.TZ = 'America/New_York'
    t.after(() => { if (before === undefined) delete process.env.TZ; else process.env.TZ = before })
    const page = repeatedFixture(`
        const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
        check(zone === 'America/New_York', 'the page is in ' + zone)
        const time = (text) => new Date(text).getTime() / 1000, clock = (at) => new Date(at * 1000).toTimeString().slice(0, 5)
        const put = (id, start, end) => ({ ...entry, repeat: null, id, title: id, first: time(start), start: time(start), end: time(end) })
        entries.splice(0, entries.length,
            put('march', '2027-03-14T09:00', '2027-03-14T10:00'), put('over march', '2027-03-14T01:00', '2027-03-14T04:00'), put('day before', '2027-03-13T09:00', '2027-03-13T10:00'),
            put('november', '2027-11-07T09:00', '2027-11-07T10:00'), put('over november', '2027-11-07T00:30', '2027-11-07T02:30'), put('twice', '2027-11-07T01:30-05:00', '2027-11-07T03:00'),
            put('late', '2027-11-08T23:30', '2027-11-09T00:30'))
        const node = (id) => $('.pc-body [data-key^="a|' + id + '|"]')
        const rows = (id) => { const s = node(id).style; return [parseFloat(s.top) / 44, (parseFloat(s.height) + 2) / 44].join() }
        const point = (type, target, x, y) => target.dispatchEvent(new PointerEvent(type, { button: 0, pointerId: 1, bubbles: true, cancelable: true, clientX: x, clientY: y }))
        const from = (target, hours, y = 2) => {
            const box = target.getBoundingClientRect(), x = box.left + 5, at = y < 0 ? box.bottom + y : box.top + y
            point('pointerdown', target, x, at); point('pointermove', target, x, at + hours * 44)
            const ghost = $('.pc-ev.ghost')?.querySelector('small').textContent
            point('pointerup', target, x, at + hours * 44)
            return ghost
        }
        const nowThere = () => { // where the line of the current time is, and when a new event is
            const now = new Date(), line = $('.pc-now'), today = +$('.pc-col').dataset.day === new Date(now).setHours(0, 0, 0, 0)
            check(line.hidden === !today && (!today || Math.abs(parseFloat(line.style.top) / 44 - now.getHours() - now.getMinutes() / 60) < 0.05), 'the current time is at ' + line.style.top)
            $('[data-act="cal-create"]').click()
            const start = $('.dlg [data-s]').value.slice(11)
            $('.dlg [data-no]').click()
            check(start === (today ? String(now.getHours() + 1).padStart(2, '0') : '09') + ':00', 'a new event is at ' + start)
        }
        const day = async (id) => { writes.length = 0; await calendar.locate({ ...entries.find((e) => e.id === id), identity: 'a' }); calendar.escape() }
        const slot = async (hour) => {
            const col = $('.pc-col'), box = col.getBoundingClientRect()
            point('pointerdown', col, box.right - 3, box.top + hour * 44 + 2); point('pointerup', col, box.right - 3, box.top + hour * 44 + 2)
            const said = $('.pc-pop.quick p').textContent.split(' · ')[1]
            calendar.escape()
            return said
        }

        await day('march')
        nowThere()
        check(rows('march') === '9,1', '09:00 on 14 March is at ' + rows('march'))
        check(rows('over march') === '1,3', '01:00 to 04:00 is drawn as ' + rows('over march'))
        check(await slot(13) === '13:00 – 14:00', 'the slot at 13:00')
        check(await slot(2) === '03:00 – 04:00', 'the slot of the hour that does not happen')
        let ghost = from(node('march'), 2)
        await settle()
        check(ghost === '11:00–12:00' && clock(writes[0].at) === '11:00', 'dragged two hours down it is at 11:00: ' + ghost + ' ' + clock(writes[0]?.at))
        await day('march')
        ghost = from(node('march').querySelector('.rs'), 1, -1)
        await settle()
        check(ghost === '09:00–11:00' && clock(writes[0].until) === '11:00', 'made an hour longer it ends at 11:00: ' + ghost)

        $('[data-act="cal-view"][data-arg="week"]').click()
        await settle()
        check(node('march').style.top === node('day before').style.top, 'in the week 09:00 is on one line')

        await day('november')
        nowThere()
        check(rows('november') === '9,1', '09:00 on 7 November is at ' + rows('november'))
        check(rows('over november') === '0.5,2', '00:30 to 02:30 is drawn as ' + rows('over november'))
        check(rows('twice') === '1.5,1.5', 'the second 01:30 is at ' + rows('twice'))
        check(await slot(1) === '01:00 – 02:00', 'the slot of the hour that happens twice')
        node('over november').focus()
        document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
        check($('.pc-pop.card p').textContent.includes('00:30 – 02:30'), 'its card')
        calendar.escape()
        // under the edge where the hours scroll: two hours down, and back to where it was taken
        const hours = $('.pc-scroll'), under = $('.pc-top').getBoundingClientRect().bottom
        hours.scrollTop += node('twice').getBoundingClientRect().top - under
        const { left, top } = node('twice').getBoundingClientRect(), scrolled = hours.scrollTop
        check(Math.abs(top - under) < 2, 'it is under the edge: ' + (top - under))
        point('pointerdown', node('twice'), left + 5, top + 5)
        for (const down of [88, 4, 0]) point('pointermove', node('twice'), left + 5, top + 5 + down)
        ghost = $('.pc-ev.ghost')?.querySelector('small').textContent
        point('pointerup', node('twice'), left + 5, top + 5)
        await settle()
        check(ghost === '01:30–03:00' && !writes.length && hours.scrollTop === scrolled, 'put where it was, the second 01:30 is still that: ' + ghost + ' ' + JSON.stringify(writes))
        // past the edge the hours do scroll
        point('pointerdown', node('twice'), left + 5, top + 5); point('pointermove', node('twice'), left + 5, top - 15)
        check(hours.scrollTop < scrolled, 'above the edge the hours scroll')
        point('pointercancel', node('twice'), left + 5, top - 15)

        await day('late')
        $('[data-act="cal-step"][data-arg="1"]').click()
        await settle()
        ghost = from(node('late').querySelector('.rs'), 1, -1)
        await settle()
        check(writes[0]?.until === time('2027-11-09T01:30'), 'the end of what began the day before is on the day it is dragged on: ' + ghost)
    `, now)
    assert.equal(await inChromium(page), 'PASS')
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
