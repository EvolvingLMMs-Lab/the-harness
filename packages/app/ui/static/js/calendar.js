// The calendar. How it is used is Google Calendar's web app: day, week, month and year; a
// click on an empty slot (or a drag over a stretch) opens a small box to name the entry, with
// "More options" for the whole form; an entry is dragged to another time or day and its lower
// edge to another length, each answered with "Saved" and Undo; a click on an entry shows a
// small card; a line marks the current time; entries at the same time stand side by side;
// entries of a whole day or longer sit in a row on top. The keys are those of "Use keyboard
// shortcuts in Google Calendar": d w m y (and 1 2 3) for the views, t today, j or n next,
// k or p previous, c create, e edit, Delete, z undo, / search, r refresh, g go to a date.
//
// What it shows is the plan's own: who put each thing there and who did it (the owner, or it on
// its own), how each ended and what the safety layer
// refused, and when it was asleep, told apart at a glance; and the model's quota. An entry put
// at a time already past was never due: it is "missed", drawn and worded as that. A calendar
// with nothing on it is an ordinary empty calendar.
//
// Whose calendar is chosen in the picker: one partner's, or those of all of them over each other
// (everything, or only what the owner put there). Each entry knows whose it is (`source`), and is
// changed there, whoever the partner in use is.
import { mountPicker } from './agent_picker.js'
import { calendarScope } from './shell_logic.js'
import { quotaText } from './settings_logic.js'
import { sashHtml } from './sash.js'
import { esc, tt, outcome, usd, word } from './i18n.js'
import { get, post, failed } from './api.js'
import { $, $$, el, on, dialog, closeDialog, dialogOpen, menu, press, toast, said, ask, confirm, loading, problem, ic, selectTriggerHtml, wireSelect } from './ui.js'
import { icon } from './icons.js'
import { prefs } from './prefs.js'
import { pageHeader } from './page-header.js'
import { meant } from './keys.js'
import { laneCapacity, layoutTimed, minutesAt, sideBySide, stretchAt, timeAt } from './calendar-layout.js'
import { movedSeries, upcoming } from './calendar-repeat.js'
import { calendarSources, readCalendars } from './calendar-sources.js'

// Pixels an hour in the day and week views; minutes a drag snaps to; pixels before a press is a drag.
const HOUR = 44, SNAP = 15, SLOP = 4
const DAY = 86400
// How much the schedule lists, and goes on by.
const LISTED = 28
// Pixels of a line of an entry, and the height from which an entry has a line for its time.
const LINE = 16, TWO_LINES = 36
// days are added on the calendar, not as 24 hours, so a change of summer time keeps midnights
const plus = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x }
const SHOW = { owner: true, own: true, sleep: true, ...prefs.get('calendar.show', {}) }
const VIEWS = [['day', '日', 'Day', 'd'], ['week', '周', 'Week', 'w'], ['month', '月', 'Month', 'm'], ['year', '年', 'Year', 'y'], ['schedule', '日程', 'Schedule', 'a']]
// The kinds the owner can give an entry; one an agent put there can have any word.
const KINDS = ['task', 'reminder', 'goal']
const kindOptions = (kind) => [...new Set([...KINDS, kind])].map((k) => ({ value: k, label: word('calendar', k) }))

let app = null
let anchor = startOfDay(new Date()), view = prefs.get('calendar.view', 'week')
let entries = [], loaded = false, broken = null, loadVersion = 0
let pop = null // the small box that is open: quick create, or an entry's card
let chosen = null // the entry the keyboard acts on
let undo = null // how to take the last change back
let query = '', found = null // the search, and what the host found for it
let clock = null, reloading = null, resizing = null
let groups = [], room = ''

function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x }
function weekStart(d) { const x = startOfDay(d); x.setDate(x.getDate() - (x.getDay() + 6) % 7); return x }
const date = (seconds) => new Date(seconds * 1000)
const secs = (d) => d.getTime() / 1000
const hm = (d) => `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
const days = () => (view === 'day' ? [startOfDay(anchor)] : Array.from({ length: 7 }, (_, i) => plus(weekStart(anchor), i)))
const WEEKDAYS = () => tt(['周一', '周二', '周三', '周四', '周五', '周六', '周日'], ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
const monthName = (d) => tt(`${d.getFullYear()}年${d.getMonth() + 1}月`, d.toLocaleString('en', { month: 'long', year: 'numeric' }))
const dayName = (d) => tt(`${d.getMonth() + 1}月${d.getDate()}日 ${WEEKDAYS()[(d.getDay() + 6) % 7]}`, d.toLocaleDateString('en', { weekday: 'short', month: 'short', day: 'numeric' }))
// a day without its weekday, with its year only when that is not this one
const dayOfYear = (d) => {
    const far = d.getFullYear() !== new Date().getFullYear()
    return tt(`${far ? d.getFullYear() + '年' : ''}${d.getMonth() + 1}月${d.getDate()}日`, d.toLocaleDateString('en', { month: 'short', day: 'numeric', ...(far ? { year: 'numeric' } : {}) }))
}
const local = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const title = () => (view === 'day' ? tt(`${anchor.getFullYear()}年${anchor.getMonth() + 1}月${anchor.getDate()}日`, anchor.toLocaleDateString('en', { weekday: 'long', month: 'long', day: 'numeric', year: 'numeric' }))
    : view === 'year' ? String(anchor.getFullYear())
        : view === 'schedule' ? `${dayOfYear(anchor)} – ${dayOfYear(plus(anchor, LISTED - 1))}`
            : monthName(view === 'week' ? weekStart(anchor) : anchor))

// what an entry is drawn as: whose it is
function cls(e) {
    if (e.kind === 'asleep' || e.kind === 'paused') return 'sleep'
    if (e.kind === 'reaction' || e.who === 'tree') return 'hidden'
    if (e.kind === 'plan' || (e.planned && e.by === 'agent' && date(e.start) > new Date())) return 'plan'
    if (e.who === 'owner' || e.by === 'owner') return 'owner'
    return 'own'
}
const missed = (e) => !!e.missed || e.outcome === 'missed' // put at a time already past: never due, nothing done
const live = (e) => (!!e.live && cls(e) !== 'sleep') || e.outcome === 'pending'
const look = (e) => cls(e) + (missed(e) ? ' missed' : '') + (e.outcome === 'waiting' ? ' wait' : '') + (live(e) ? ' live' : '')
const shownKind = (c) => c !== 'hidden' && SHOW[c === 'plan' ? 'own' : c] !== false
const categoryOf = (e) => { const c = cls(e); return c === 'plan' ? 'own' : c }
const categoryName = (cat) => ({
    owner: tt('计划任务', 'Scheduled'),
    own: tt('自主运行', 'Autonomous'),
}[cat] || tt('日程', 'Events'))
const scheduled = (e) => !!e.planned && !String(e.id).startsWith('log-') // it can be changed; what was done is a record
const nameOf = (e) => (e.label ? `${e.title} · ${e.label}` : e.title) // over each other, an entry says whose it is
const keyOf = (e) => `${e.source}|${e.id}|${e.start}`
const whole = (e) => e.end - e.start >= DAY // a whole day or longer: the row on top
const visible = () => entries.filter((e) => shownKind(cls(e)))
const who = (e) => e.planned && !['owner', 'agent'].includes(e.by) ? e.by : ({ own: tt('自主运行', 'Autonomous'), owner: tt('计划任务', 'Scheduled') }[e.who]
    || (e.by === 'owner' ? tt('计划任务', 'Scheduled') : tt('自主运行', 'Autonomous')))
function span(e) {
    const a = date(e.start), b = date(e.end)
    if (live(e)) return `${dayName(a)} · ${hm(a)} – ${tt('现在', 'now')}`
    if (whole(e)) { const last = plus(b, b.getHours() || b.getMinutes() ? 0 : -1); return a.toDateString() === last.toDateString() ? dayName(a) : `${dayName(a)} – ${dayName(last)}` }
    return `${dayName(a)} · ${hm(a)}${e.has_end === false && e.planned ? '' : ' – ' + hm(b)}`
}

function range() {
    if (view === 'schedule') return [startOfDay(anchor), plus(startOfDay(anchor), LISTED)]
    if (view === 'month') { const a = new Date(anchor.getFullYear(), anchor.getMonth(), 1); return [weekStart(a), plus(weekStart(a), 42)] }
    if (view === 'year') return [new Date(anchor.getFullYear(), 0, 1), new Date(anchor.getFullYear() + 1, 0, 1)]
    const d = days(); return [d[0], plus(d[d.length - 1], 1)]
}
const stretch = () => { const [from, to] = range(); return { from: from.toISOString(), to: to.toISOString() } }

// `source`: the partner whose calendar is shown; '' for all of them, null for what the owner put in any.
let source, calendarFor, roster = []
const sources = () => calendarSources(app.identities || [app.identity])

function selectSource(id, list = sources()) {
    roster = list
    if (id !== source) undo = null
    source = id
    ++asked
    entries = []; loaded = false; broken = null; found = null
    chosen = null; dragging = null
    closePop()
}

function updatePicker() {
    const list = sources()
    const available = !source || list.some(s => s.id === source)
    // A query can outlive a rename, retirement or creation. Drop the old results
    // (and any pending search) before reading from the new set of calendars.
    const changed = list.length !== roster.length || list.some((s, i) => s.id !== roster[i].id || s.label !== roster[i].label)
    if (!available || changed) {
        selectSource(available ? source : app.identity.id, list)
        draw()
    }
    mountPicker($('.pc-agent-slot'), app, { calendar: true, selected: source, onSelect(id) {
        selectSource(id)
        draw()
        load()
        quota()
        if (query) search()
    } })
}

async function readRange(params) {
    const read = identity => get('/api/agent/calendar', { identity, ...params })
    if (source) {
        const at = source, got = await read(at)
        return got && { entries: got.entries.map(e => ({ ...e, source: at })) }
    }
    const result = await readCalendars(sources(), read)
    if (result.unavailable) {
        const names = result.unavailable.join(tt('、', ', '))
        return { error: tt(`无法加载日历：${names}`, `Could not load calendars: ${names}`) }
    }
    return { entries: calendarScope(result.entries, source === null) }
}

// ── the frame ──
export async function open(given) {
    app = given
    ++loadVersion; query = ''
    const host = $('.pc')
    host.innerHTML = frameHtml()
    wireFrame(host)
    await load()
    quota()
}

export function frameHtml() {
    return `${pageHeader(tt('日历', 'Calendar'))}
<div class="pc-main">
  <div class="pc-left"><button type="button" class="pc-create" data-act="cal-create" data-tip="${tt('新建', 'Create')}" data-keys="C">${icon('plus', 14)}<span>${tt('创建', 'Create')}</span></button>
    <div class="pc-mini"></div>
    <fieldset class="pc-cals"><legend>${tt('筛选', 'Filters')}</legend>
      ${[['owner', tt('计划任务', 'Scheduled')], ['own', tt('自主运行', 'Autonomous')], ['sleep', tt('暂停 / 休眠', 'Paused / Asleep')]]
        .map(([k, n]) => `<label class="${k}"><input type="checkbox" data-cal="${k}"${SHOW[k] ? ' checked' : ''}><i></i><span>${n}</span></label>`).join('')}</fieldset>
    <div class="pc-budget" hidden><b>${tt('额度', 'Budget')}</b><div class="ubar"><i></i></div><small></small></div>
    <div class="pc-agent-slot"></div>
  </div>
  ${sashHtml('side')}
  <div class="pc-content">
    <div class="pc-head">
      <button type="button" class="pc-today" data-act="cal-today" data-tip="${tt('回到今天', 'Go to today')}" data-keys="T">${tt('今天', 'Today')}</button>${ic('left', tt('上一段', 'Previous'), { act: 'cal-step', keys: 'K', cls: 'prev', attrs: 'data-arg="-1"' })}${ic('right', tt('下一段', 'Next'), { act: 'cal-step', keys: 'J', cls: 'next', attrs: 'data-arg="1"' })}<h2></h2>
      <input type="search" class="pc-find" placeholder="${tt('搜索日历', 'Search calendar')}" aria-label="${tt('搜索日历', 'Search calendar')}" data-tip="${tt('搜索', 'Search')}" data-keys="/">${ic('search', tt('搜索日历', 'Search calendar'), { act: 'cal-search', keys: '/', cls: 'pc-find-open' })}
      <span class="pc-views seg" role="radiogroup" aria-label="${tt('视图', 'View')}">${VIEWS.map(([k, z, e, key]) => `<button type="button" role="radio" aria-checked="${k === view}" data-act="cal-view" data-arg="${k}" data-tip="${tt(z + '视图', e + ' view')}" data-keys="${key.toUpperCase()}">${tt(z, e)}</button>`).join('')}</span>
      ${selectTriggerHtml({ cls: 'pc-views-sel', value: view, label: (() => { const cur = VIEWS.find(([k]) => k === view) || VIEWS[0]; return tt(cur[1], cur[2]) })(), attrs: `aria-label="${esc(tt('切换视图', 'Switch view'))}"` })}</div>
    <div class="pc-body">${loading()}</div>
  </div>
</div>`
}

function wireFrame(host) {
    // Reuse the shared header control inside the calendar toolbar.
    const toggle = host.querySelector('.cu-head [data-act="side-toggle"]')
    toggle.classList.remove('show-side')
    toggle.dataset.tip = tt('切换左栏', 'Toggle sidebar')
    toggle.setAttribute('aria-label', toggle.dataset.tip)
    host.querySelector('.pc-head').prepend(toggle)
    $$('[data-cal]', host).forEach((box) => { box.onchange = () => { SHOW[box.dataset.cal] = box.checked; prefs.set('calendar.show', SHOW); draw() } })
    selectSource(calendarFor === app.identity.id ? source : app.identity.id)
    calendarFor = app.identity.id
    const viewSel = host.querySelector('.pc-views-sel')
    if (viewSel) {
        wireSelect(viewSel, {
            options: VIEWS.map(([k, z, e]) => ({ value: k, label: tt(z, e) })),
            value: view,
            align: 'end',
            onChange: (val) => { view = val; prefs.set('calendar.view', view); load() },
        })
    }
    const find = host.querySelector('.pc-find')
    let asking = null
    // Where there is no room for the field a button is there for it; the field is there while it is typed in or something is searched for.
    find.onfocus = () => find.parentNode.classList.add('finding')
    find.onblur = () => { if (!find.value && document.activeElement !== find) find.parentNode.classList.remove('finding') } // not when the window alone loses the keyboard
    find.oninput = () => { query = find.value.trim(); clearTimeout(asking); asking = setTimeout(search, 200) }
    const body = host.querySelector('.pc-body')
    wirePointer(body)
    if (resizing) resizing.disconnect()
    resizing = new ResizeObserver(() => {
        const col = body.querySelector('.pc-col')
        if (app.view === 'calendar' && col && !pop && !dragging && roomOf(col) !== room) draw()
    })
    resizing.observe(body)
    clearInterval(clock); clock = setInterval(() => { if (app.view === 'calendar') nowLine(); else clearInterval(clock) }, 30000)
    clearInterval(reloading); reloading = setInterval(() => { if (app.view !== 'calendar') return clearInterval(reloading); if (!pop && !dragging && !dialogOpen() && !document.hidden) load(true) }, 30000)
}

export async function load(quiet = false) {
    updatePicker()
    const version = ++loadVersion
    const asked = `${view}/${anchor.getTime()}`
    const got = await readRange(stretch())
    if (version !== loadVersion || asked !== `${view}/${anchor.getTime()}` || app.view !== 'calendar') return
    if (got?.error) { broken = got; draw(); return }
    if (!got) { if (!loaded || !quiet) { broken = failed.get('/api/agent/calendar'); draw() } return }
    broken = null; loaded = true
    entries = got.entries || []
    if (!quiet || (!dragging && !pop && !document.activeElement?.closest('.pc-group'))) draw()
}
// Have `identity` change its calendar. The host answers with the stretch after it and what it made of the entry.
async function send(identity, body) {
    const shown = source, asked = stretch()
    const r = await post('/api/agent/calendar', { identity, ...body, ...asked })
    if (source !== shown) return null // another calendar was chosen meanwhile
    if (!r.ok) return r
    found = null
    if (stretch().from !== asked.from || stretch().to !== asked.to) load(true)
    else {
        const label = source ? undefined : roster.find((s) => s.id === identity)?.label
        const after = calendarScope((r.data.entries || []).map((e) => ({ ...e, source: identity, label })), source === null)
        entries = [...entries.filter((e) => e.source !== identity), ...after].sort((a, b) => a.start - b.start)
    }
    return r
}
// `back`: how to take the change back (said with "Undo", and done by z).
function done(made, text, back) {
    undo = back ? () => back(made) : null
    draw()
    // put at a time already past: it is kept as missed, and says so
    toast(made.missed && !made.repeat ? `${text} · ${outcome('missed')}` : text, undo ? { action: { label: tt('撤销', 'Undo'), keys: 'Z', run: undoLast } } : {})
}
async function change(identity, body, text, back) {
    undo = null // the change before it is not what z takes back while this one is on its way
    const r = await send(identity, body)
    if (!r) return
    if (!r.ok) { said(r, tt('修改失败', 'Failed to update')); draw(); return }
    done(body.action === 'remove' ? {} : r.data.result, text, back)
}
function undoLast() {
    if (!undo) return toast(tt('没有可撤销的', 'Nothing to undo'))
    const back = undo
    undo = null
    $$('.toast.has-act').forEach((old) => old.remove())
    return back()
}
const now = () => Date.now() / 1000
const SAVED = () => tt('已保存', 'Saved'), UNDONE = () => tt('已撤销', 'Undone')
const removed = (identity) => (made) => change(identity, { action: 'remove', id: made.id }, UNDONE())
// An entry that repeats is one entry: all of its times go with it, so that is asked first.
async function remove(e) {
    closePop(true)
    if (e.repeat && !await confirm({ title: word('calendar', 'delete repeated', { name: e.title }), text: word('calendar', 'not one deleted'), yes: word('calendar', 'delete all'), danger: true })) return
    chosen = null
    return change(e.source, { action: 'remove', id: e.id }, tt('已删除', 'Deleted'), () => change(e.source, { action: 'restore', id: e.id }, tt('已恢复', 'Restored')))
}
const add = (identity, fields) => change(identity, { action: 'add', ...fields }, SAVED(), removed(identity))
// The time an entry is given so that this occurrence of it is at `start`, and the end that makes it last that long.
const timeFor = (e, start) => (e.repeat ? movedSeries(e, start, now()) : start)
const endFor = (e, lasts, at = e.first) => (lasts === null ? null : at + lasts)
const lastsOf = (e) => (e.has_end === false ? null : e.end - e.start)
const timeBefore = (e) => (e.repeat ? upcoming(e.first, e.repeat, now()) : e.start)
// An entry that repeats has one time and one length for all its occurrences, and is shown from its time on.
const allAtOnce = (e, moved) => (moved && e.first <= now() ? tt('不能只改这一次；已经过去的几次不再显示。', 'It cannot be changed for one occurrence only; past occurrences are no longer shown.')
    : tt('不能只改这一次。', 'It cannot be changed for one occurrence only.'))
async function reschedule(e, fields, back) {
    if (e.repeat && !await confirm({ title: tt(`修改全部重复的“${e.title}”？`, `Change all occurrences of “${e.title}”?`), text: allAtOnce(e, 'at' in fields), yes: tt('全部修改', 'Change all') })) return
    change(e.source, { action: 'update', id: e.id, ...fields }, SAVED(), () => change(e.source, { action: 'update', id: e.id, ...back() }, UNDONE()))
}
function move(e, start) {
    const at = timeFor(e, start)
    if (at !== e.first) reschedule(e, { at }, () => ({ at: timeBefore(e) }))
}
const resize = (e, end) => reschedule(e, { until: endFor(e, end - e.start) }, () => ({ until: endFor(e, lastsOf(e)) }))
const edit = (e) => form({ ...e, edit: e })

// ── drawing ──
function mini() {
    const m = new Date(anchor.getFullYear(), anchor.getMonth(), 1), s = weekStart(m), today = startOfDay(new Date()).getTime()
    const [from, to] = range()
    $('.pc-mini').innerHTML = `<div class="mh"><b>${monthName(anchor)}</b>${ic('left', tt('上个月', 'Previous month'), { act: 'cal-month', attrs: 'data-arg="-1"' })}${ic('right', tt('下个月', 'Next month'), { act: 'cal-month', attrs: 'data-arg="1"' })}</div><div class="mg">${tt('一二三四五六日', 'MTWTFSS').split('').map((d) => `<i>${d}</i>`).join('')}`
        + Array.from({ length: 42 }, (_, i) => {
            const d = plus(s, i)
            return `<button type="button" tabindex="-1" data-act="cal-goto" data-arg="${d.getTime()}" aria-label="${esc(dayName(d))}" class="${d.getTime() === today ? 'on' : ''}${d.getMonth() !== m.getMonth() ? ' out' : ''}${['day', 'week', 'schedule'].includes(view) && d >= from && d < to ? ' in' : ''}">${d.getDate()}</button>`
        }).join('') + '</div>'
}

function draw() {
    closePop()
    const host = $('.pc'); if (!host || !host.querySelector('.pc-body')) return
    mini()
    const name = host.querySelector('.pc-head h2')
    name.textContent = name.title = title()
    $$('.pc-views button', host).forEach((b) => b.setAttribute('aria-checked', b.dataset.arg === view))
    const viewSel = host.querySelector('.pc-views-sel')
    if (viewSel) viewSel.value = view
    const body = host.querySelector('.pc-body')
    body.className = `pc-body v-${query ? 'find' : view}`
    if (broken) { body.innerHTML = problem(broken, { title: tt('日历加载失败', 'Calendar could not be loaded'), retry: 'cal-refresh' }); return }
    if (!loaded) { body.innerHTML = loading(); return }
    if (query) return results(body)
    if (view === 'schedule') return schedule(body)
    if (view === 'month') month(body)
    else if (view === 'year') year(body)
    else grid(body)
    if (chosen) { const back = nodeOf(chosen); if (back) back.classList.add('sel'); else chosen = null }
}

function schedule(body) {
    const planned = visible().filter(scheduled)
    if (!planned.length) {
        body.innerHTML = `<div class="pc-sched"><div class="st st-empty"><b>${tt('空', 'Empty')}</b><button type="button" class="b" data-act="cal-create">${icon('plus', 14)}${tt('新建日程', 'New event')}</button></div></div>`
        return
    }
    body.innerHTML = `<div class="pc-sched">${planned.map((e) => `<div class="sched-row" data-key="${esc(keyOf(e))}">
        <i class="sw ${cls(e)}"></i>
        <div class="sched-main"><b>${esc(nameOf(e))}</b><small>${esc(span(e))}${e.repeat ? ` · ${e.repeat === 'daily' ? tt('每天', 'Daily') : tt('每周', 'Weekly')}` : ''}${e.note ? ` · ${esc(e.note)}` : ''}</small></div>
        <span class="sched-kind">${esc(word('calendar', e.kind))}</span>
        <div class="sched-acts">
            <button type="button" class="b quiet" data-sched="edit">${tt('编辑', 'Edit')}</button>
            <button type="button" class="b quiet danger" data-sched="delete">${tt('删除', 'Delete')}</button>
        </div>
    </div>`).join('')}</div>`
    for (const b of body.querySelectorAll('[data-sched]')) b.onclick = () => (b.dataset.sched === 'edit' ? edit : remove)(entryOf(b.closest('.sched-row')))
}

const priority = (e) => e.outcome === 'waiting' || e.refused || ['failed', 'refused'].includes(e.outcome) ? 0
    : live(e) || (e.planned && !missed(e) && e.start >= Date.now() / 1000) ? 1 : 2
function sameEntry(a, b) {
    if (a.source !== b.source || a.start !== b.start) return false
    if (!String(a.id).startsWith('log-') || !String(b.id).startsWith('log-')) return String(a.id) === String(b.id)
    // Log IDs are assigned within each response, so search and day view can number the same entry differently.
    return ['end', 'title', 'kind', 'who', 'chat', 'outcome', 'note'].every((k) => a[k] === b[k])
}
const entryCount = (n) => tt(`${n} 项`, `${n} ${n === 1 ? 'event' : 'events'}`)
const groupTime = ({ start, end }) => {
    const a = hm(date(start)), b = hm(date(end))
    return a === b ? a : `${a}–${b}`
}
const statusText = (status) => status === 'waiting' ? tt('待处理', 'Pending') : outcome(status)
const mark = (e) => { const oc = e.refused ? 'refused' : missed(e) ? 'missed' : e.outcome; return oc && oc !== 'waiting' ? `<span class="oc ${esc(oc)}" title="${esc(outcome(oc))}"></span>` : '' }
const label = (e) => `${nameOf(e)}, ${span(e)}, ${who(e)}${e.refused ? ', ' + tt('被安全层拒绝', 'refused by the safety layer') : missed(e) ? ', ' + outcome('missed') : e.outcome ? ', ' + statusText(e.outcome) : ''}`
const nodeOf = (e) => $(`.pc-body [data-key="${CSS.escape(keyOf(e))}"]`)
const entryOf = (node) => (query ? found.entries : entries).find((e) => keyOf(e) === node.dataset.key)
const attrs = (e) => `data-key="${esc(keyOf(e))}" aria-label="${esc(label(e))}" data-tip="${esc(nameOf(e))}"`
const pixels = (day, time) => minutesAt(day, time) / 60 * HOUR
const roomOf = (col) => `${laneCapacity(col.clientWidth, view)}/${sideBySide(col.clientWidth)}`

function grid(body) {
    const ds = days(), today = startOfDay(new Date()).getTime(), names = WEEKDAYS()
    const from = secs(ds[0]), list = visible()
    // the row on top: what lasts a whole day or longer, each across the days it covers
    const top = []
    for (const e of list.filter((x) => whole(x) && cls(x) !== 'sleep')) {
        const a = Math.max(0, Math.floor(minutesAt(from, e.start) / 1440)), b = Math.min(ds.length, Math.ceil(minutesAt(from, e.end) / 1440))
        if (b <= 0 || a >= ds.length) continue
        let lane = 0
        while (top.some((t) => t.lane === lane && t.a < b && a < t.b)) lane++
        top.push({ e, a, b, lane })
    }
    const allday = !top.length ? '' : `<div class="pc-allday" style="--days:${ds.length}"><span class="gut">${tt('全天', 'all day')}</span><div class="lanes" style="--lanes:${Math.max(1, ...top.map((t) => t.lane + 1))}">`
        + ds.map((d, i) => `<div class="cell" data-day="${d.getTime()}" style="grid-column:${i + 1};grid-row:1 / -1"></div>`).join('')
        + top.map((t) => `<button type="button" class="pc-ev bar ${look(t.e)}${scheduled(t.e) ? ' can' : ''}" ${attrs(t.e)} style="grid-column:${t.a + 1} / ${t.b + 1};grid-row:${t.lane + 1}"><b>${esc(nameOf(t.e))}</b>${mark(t.e)}</button>`).join('') + `</div></div>`
    const columns = ds.map((d, i) => `<div class="pc-col${d.getTime() === today ? ' on' : ''}" data-day="${d.getTime()}" style="grid-column:${i + 2}"></div>`).join('')
    const keep = body.querySelector('.pc-scroll') ? body.querySelector('.pc-scroll').scrollTop : null
    body.style.setProperty('--days', ds.length)
    body.innerHTML = `<div class="pc-scroll" tabindex="-1"><div class="pc-top"><div class="pc-days" style="--days:${ds.length}"><span class="gut"></span>${ds.map((d) => `<button type="button" class="pc-dayh${d.getTime() === today ? ' on' : ''}" data-act="cal-day" data-arg="${d.getTime()}" aria-label="${esc(dayName(d))}"><span>${names[(d.getDay() + 6) % 7]}</span><b>${d.getDate()}</b></button>`).join('')}</div>`
        + allday + `</div><div class="pc-grid" style="--days:${ds.length};--hour:${HOUR}px">`
        + Array.from({ length: 24 }, (_, i) => `<div class="pc-hour" style="top:${i * HOUR}px"><span>${i ? String(i).padStart(2, '0') + ':00' : ''}</span></div>`).join('')
        + columns + `<div class="pc-now" hidden></div></div></div>`
    groups = []
    const cols = $$('.pc-col', body)
    const width = cols[0].clientWidth
    room = roomOf(cols[0])
    cols.forEach((col, i) => {
        const start = secs(ds[i]), end = secs(plus(ds[i], 1))
        const here = list.filter((e) => (!whole(e) || cls(e) === 'sleep') && e.start < end && Math.max(e.end, e.start + 1) > start)
        const px = (time) => pixels(start, time)
        const sleepLabel = (e) => {
            if (e.kind === 'paused') {
                return e.live ? tt('暂停中', 'Paused') : tt('已暂停', 'Paused')
            }
            return e.live ? tt('休眠中', 'Asleep') : tt('已休眠', 'Asleep')
        }
        const dayBottom = 24 * HOUR
        const bands = here.filter((e) => cls(e) === 'sleep').map((e) => {
            const y0 = px(Math.max(e.start, start))
            const y1 = px(Math.min(e.end, end))
            const h = Math.max(14, Math.min(dayBottom - y0, y1 - y0))
            const text = sleepLabel(e)
            const tip = `${text} · ${hm(date(Math.max(e.start, start)))}–${e.live ? tt('现在', 'now') : hm(date(Math.min(e.end, end)))}`
            return `<div class="pc-sleep${e.live ? ' live' : ''}" style="top:${y0}px;height:${h}px" title="${esc(tip)}">${h >= 18 ? `<span>${esc(text)}</span>` : ''}</div>`
        }).join('')
        const items = here.filter((e) => cls(e) !== 'sleep').map((e) => {
            const y = px(Math.max(e.start, start))
            const top = Math.max(0, Math.min(y, dayBottom - 18))
            return { entry: e, priority: priority(e), category: categoryOf(e), top, bottom: Math.min(dayBottom, Math.max(top + 18, px(Math.min(e.end, end)) - 2)) }
        })
        col.innerHTML = bands + layoutTimed(items, laneCapacity(width, view), HOUR, dayBottom, sideBySide(width)).map((item) => timedEntry(item, start, end)).join('')
    })
    const scroll = body.querySelector('.pc-scroll')
    scroll.scrollTop = keep !== null ? keep : Math.max(0, (new Date().getHours() - 2) * HOUR)
    nowLine()
}
function timedEntry({ entry: e, group, category, top, bottom, leftPct, widthPct }, day, dayEnd) {
    const height = bottom - top, lines = Math.max(1, Math.floor((height - 6) / LINE))
    const style = `top:${top}px;height:${height}px;left:calc(${leftPct.toFixed(2)}% + 2px);width:calc(${widthPct.toFixed(2)}% - 4px);--lines:${lines}`
    if (group) {
        const start = Math.max(day, Math.min(...group.map((x) => x.start)))
        const end = Math.min(dayEnd, Math.max(...group.map((x) => x.end)))
        const ordered = [...group].sort((a, b) => priority(a) - priority(b) || a.start - b.start)
        const g = { start, end, category, entries: ordered }
        const index = groups.push(g) - 1
        const urgent = group.filter((x) => priority(x) === 0).length
        const running = group.filter(live).length
        const plans = category === 'owner' ? 0 : group.filter((x) => !live(x) && priority(x) === 1).length
        const states = [urgent && tt(`${urgent} 需关注`, `${urgent} flagged`), running && tt(`${running} 进行中`, `${running} running`), plans && tt(`${plans} 计划`, `${plans} planned`)].filter(Boolean)
        const summary = [categoryName(category), groupTime(g), entryCount(group.length), ...states].join(' · ')
        // the titles that have a line, and what is left on the last one
        const named = lines === 1 ? 1 : group.length <= lines && !states.length ? group.length : Math.min(group.length, lines - 1)
        const more = group.length - named
        const rest = [more && `+${more}`, lines > 1 && states[0]].filter(Boolean).join(' · ')
        return `<button type="button" class="pc-ev pc-group ${esc(category)}${urgent ? ' flagged' : ''}${lines === 1 ? ' brief' : ''}" data-group="${index}" style="${style}" aria-haspopup="dialog" aria-expanded="false" aria-label="${esc(summary)}" data-tip="${esc(summary)}">`
            + ordered.slice(0, named).map((x) => `<b>${esc(nameOf(x))}</b>`).join('') + (rest ? `<small>${esc(rest)}</small>` : '') + '</button>'
    }
    const at = hm(date(e.start)), to = live(e) ? tt('现在', 'now') : e.has_end === false ? '' : hm(date(e.end))
    const brief = height < TWO_LINES
    return `<button type="button" class="pc-ev ${look(e)}${scheduled(e) ? ' can' : ''}${brief ? ' brief' : ''}" ${attrs(e)} style="${style}">`
        + (brief ? `<span class="pc-line"><time>${at}</time><b>${esc(nameOf(e))}</b></span>`
            : `<b>${esc(nameOf(e))}</b><small><time>${at}</time>${to ? `<time>–${to}</time>` : ''}</small>`)
        + `${mark(e)}${scheduled(e) && e.end <= dayEnd ? '<i class="rs"></i>' : ''}</button>`
}

function nowLine() {
    const line = $('.pc-now'); if (!line) return
    const ds = days(), now = new Date(), k = ds.findIndex((d) => d.getTime() === startOfDay(now).getTime())
    line.hidden = k < 0
    if (k < 0) return
    line.style.top = pixels(secs(ds[k]), secs(now)) + 'px'
    line.style.left = `calc(var(--gut) + ${k} * (100% - var(--gut)) / ${ds.length})`
    line.style.width = `calc((100% - var(--gut)) / ${ds.length})`
}

function month(body) {
    const m = new Date(anchor.getFullYear(), anchor.getMonth(), 1), s = weekStart(m), today = startOfDay(new Date()).getTime()
    const list = visible().filter((e) => cls(e) !== 'sleep')
    body.innerHTML = `<div class="pc-wk">${WEEKDAYS().map((n) => `<span>${n}</span>`).join('')}</div><div class="pc-month">` + Array.from({ length: 42 }, (_, i) => {
        const d = plus(s, i), a = secs(d), b = secs(plus(d, 1))
        const here = list.filter((e) => e.start < b && Math.max(e.end, e.start + 1) > a && (whole(e) || (e.start >= a))).sort((x, y) => (whole(y) - whole(x)) || x.start - y.start)
        const room = 3
        return `<div class="cell${d.getMonth() !== m.getMonth() ? ' out' : ''}${d.getTime() === today ? ' on' : ''}" data-day="${d.getTime()}">`
            + `<button type="button" class="num" data-act="cal-day" data-arg="${d.getTime()}" aria-label="${esc(dayName(d))}">${d.getDate()}</button>`
            + here.slice(0, room).map((e) => `<button type="button" class="pc-ev chip ${look(e)}${scheduled(e) ? ' can' : ''}" ${attrs(e)}><span class="pc-line">${whole(e) ? '' : `<time>${hm(date(e.start))}</time>`}<b>${esc(nameOf(e))}</b></span>${mark(e)}</button>`).join('')
            + (here.length > room ? `<button type="button" class="more" data-act="cal-day" data-arg="${d.getTime()}">${tt(`还有 ${here.length - room} 项`, `${here.length - room} more`)}</button>` : '') + `</div>`
    }).join('') + `</div>`
}

function year(body) {
    const today = startOfDay(new Date()).getTime()
    const count = new Map()
    for (const e of visible().filter((x) => cls(x) !== 'sleep')) { const k = startOfDay(date(e.start)).getTime(); count.set(k, (count.get(k) || 0) + 1) }
    body.innerHTML = `<div class="pc-year">` + Array.from({ length: 12 }, (_, k) => {
        const m = new Date(anchor.getFullYear(), k, 1), s = weekStart(m)
        return `<div class="ym"><button type="button" class="yt" data-act="cal-month-open" data-arg="${m.getTime()}">${tt(`${k + 1}月`, m.toLocaleString('en', { month: 'long' }))}</button><div class="mg">${tt('一二三四五六日', 'MTWTFSS').split('').map((d) => `<i>${d}</i>`).join('')}`
            + Array.from({ length: 42 }, (_, i) => {
                const d = plus(s, i)
                if (d.getMonth() !== k) return '<span></span>'
                const n = count.get(d.getTime()) || 0
                return `<button type="button" data-act="cal-day" data-arg="${d.getTime()}" class="${d.getTime() === today ? 'on' : ''}${n ? ' has' : ''}" aria-label="${esc(dayName(d) + (n ? tt(`，${n} 项日程`, `, ${n} entr${n === 1 ? 'y' : 'ies'}`) : ''))}"${n ? ` data-tip="${esc(tt(`${n} 项日程`, `${n} entr${n === 1 ? 'y' : 'ies'}`))}"` : ''}>${d.getDate()}</button>`
            }).join('') + `</div></div>`
    }).join('') + `</div>`
}

// ── search: the host looks through titles and notes, a year either side of today ──
let asked = 0
async function search() {
    if (!query) { found = null; return draw() }
    const mine = ++asked, q = query
    const got = await readRange({ q })
    if (mine !== asked || q !== query) return // a newer search is on its way
    found = { q, entries: got?.entries, error: got?.error ? got : failed.get('/api/agent/calendar') }
    draw()
}
function results(body) {
    if (!found || found.q !== query) { body.innerHTML = loading(tt('搜索中…', 'Searching…')); if (!found) search(); return }
    if (!found.entries) { body.innerHTML = problem(found.error, { title: tt('搜索失败', 'Search failed'), retry: 'cal-refresh' }); return }
    const hits = found.entries.filter((e) => cls(e) !== 'sleep' && cls(e) !== 'hidden')
    body.innerHTML = `<div class="pc-found">` + (hits.length ? `<p>${entryCount(hits.length)}</p>`
        + hits.map((e) => `<button type="button" class="hit" data-act="cal-hit" data-key="${esc(keyOf(e))}"><i class="sw ${cls(e)}"></i><span class="when">${esc(span(e))}</span><b>${esc(nameOf(e))}</b>${mark(e)}<span class="who">${esc(who(e))}</span></button>`).join('')
        : `<div class="st st-empty"><b>${tt('没有找到', 'Nothing found')}</b></div>`) + `</div>`
}

// ── the small boxes: quick create, and an entry's card ──
function closePop(refocus = false) {
    if (!pop) return false
    const back = pop._back
    if (back?.matches('.pc-group')) { back.setAttribute('aria-expanded', 'false'); back.classList.remove('sel'); chosen = null }
    pop.remove(); pop = null
    $$('.pc .ghost').forEach((g) => g.remove())
    if (refocus && back && document.contains(back)) back.focus()
    return true
}
function positionPop(box, rect) {
    const w = box.offsetWidth, h = box.offsetHeight
    let left = rect.right + 8
    if (left + w > innerWidth - 8) left = rect.left - w - 8
    if (left < 8) left = Math.max(8, Math.min(innerWidth - w - 8, rect.left))
    box.style.left = left + 'px'
    box.style.top = Math.max(8, Math.min(innerHeight - h - 8, rect.top - 8)) + 'px'
}
function place(box, rect) {
    $('.pc').append(box)
    positionPop(box, rect)
    pop = box
    box.addEventListener('keydown', (e) => {
        if (e.key !== 'Tab') return
        const all = $$('button, input, select, textarea', box).filter((n) => !n.disabled && n.offsetParent !== null)
        if (!all.length) return
        const focused = document.activeElement
        if (e.shiftKey && (focused === box || focused === all[0])) { e.preventDefault(); all.at(-1).focus() }
        else if (!e.shiftKey && focused === all.at(-1)) { e.preventDefault(); all[0].focus() }
    })
}

// Whose calendar a new entry goes to: the one shown; with all of them shown it can be chosen, and is at first that of the partner in use.
const partnerField = () => (source ? '' : `<label><span>${tt('伙伴', 'Agent')}</span>${selectTriggerHtml({ cls: 'field', attrs: 'data-partner' })}</label>`)
function wirePartner(box, at = app.identity.id) {
    const field = box.querySelector('[data-partner]')
    if (field) wireSelect(field, { options: roster.map((s) => ({ value: s.id, label: s.label })), value: at })
    return () => field?.value || source
}

// Quick create: a title for the stretch that was clicked or dragged out; Enter saves.
function quick(start, end, rect, back) {
    closePop()
    const kind = end - start >= DAY ? 'goal' : 'task', kinds = kindOptions(kind)
    const box = el('form', 'pc-pop quick', `<input type="text" data-title placeholder="${tt('添加标题', 'Add title')}" aria-label="${tt('标题', 'Title')}">`
        + `<p>${esc(span({ start, end, has_end: true }))}</p>`
        + `<label><span>${tt('种类', 'Kind')}</span>${selectTriggerHtml({ cls: 'field', value: kind, label: word('calendar', kind), attrs: 'data-kind' })}</label>${partnerField()}`
        + `<div class="pa"><button type="button" class="b quiet" data-more>${tt('更多选项', 'More options')}</button><button type="submit" class="b pri">${tt('保存', 'Save')}</button></div>`)
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', tt('新建日程', 'New event'))
    box._back = back
    place(box, rect)
    wireSelect(box.querySelector('[data-kind]'), { options: kinds, value: kind })
    const partner = wirePartner(box)
    const name = box.querySelector('[data-title]')
    name.focus()
    box.onsubmit = async (e) => {
        e.preventDefault()
        const fields = { title: name.value.trim() || tt('（无标题）', '(No title)'), at: start, until: end, kind: box.querySelector('[data-kind]').value }, whose = partner()
        closePop()
        await add(whose, fields)
    }
    box.querySelector('[data-more]').onclick = () => { const fields = { title: name.value.trim(), start, end, kind: box.querySelector('[data-kind]').value, whose: partner() }; closePop(); form(fields) }
}

// An entry's card: who put it there, what was done, how it ended; edit and delete for what the owner can change.
function card(e, target, container = null) {
    if (!container) closePop()
    chosen = e
    $$('.pc-ev.sel').forEach((n) => n.classList.remove('sel')); target.classList.add('sel')
    const oc = e.refused ? 'refused' : missed(e) ? 'missed' : e.outcome
    const c = cls(e)
    const what = e.planned ? (e.by === 'owner' ? word('calendar', 'created by you') : e.by === 'agent' ? word('calendar', 'created by the agent') : word('calendar', 'created by', { name: e.by }))
        : word('calendar', e.who === 'owner' ? 'requested' : 'on its own')
    const box = container || el('div', 'pc-pop card')
    box.classList.add('card')
    box.innerHTML = (container ? `<button type="button" class="pc-group-back" data-back>← ${esc(groupTime(groups[+target.dataset.group]))}</button>` : '')
        + `<div class="ph"><i class="sw ${c}"></i><b>${esc(nameOf(e))}</b><span class="pt">`
        + (scheduled(e) ? ic('edit', tt('编辑', 'Edit'), { keys: 'E', attrs: 'data-edit' }) + ic('trash', tt('删除', 'Delete'), { keys: 'Delete', attrs: 'data-delete' }) : '')
        + ic('close', tt('关闭', 'Close'), { keys: 'Esc', attrs: 'data-close' }) + `</span></div><p>${esc(span(e))}${e.repeat ? ` · ${e.repeat === 'daily' ? tt('每天', 'every day') : tt('每周', 'every week')}` : ''}</p>`
        + `<dl><dt>${tt('谁', 'Who')}</dt><dd>${esc(what)}</dd>`
        + (e.planned ? `<dt>${tt('种类', 'Kind')}</dt><dd>${esc(word('calendar', e.kind))}</dd>` : '')
        + (oc ? `<dt>${tt('结果', 'Outcome')}</dt><dd><span class="oc ${esc(oc)}">${esc(statusText(oc))}</span>${e.refused ? ' ' + esc(tt('安全层拒绝了其中一步', 'the safety layer refused a step')) : ''}</dd>` : e.planned && date(e.start) > new Date() ? `<dt>${tt('结果', 'Outcome')}</dt><dd>${tt('尚未到期', 'Not due yet')}</dd>` : '')
        + (e.place ? `<dt>${tt('在哪里', 'Where')}</dt><dd>${esc(e.place)}</dd>` : '')
        + (e.note ? `<dt>${tt('备注', 'Note')}</dt><dd>${esc(e.note)}</dd>` : '') + `</dl>`
        + (e.chat ? `<div class="pa"><button type="button" class="b" data-chat>${tt('打开对应对话', 'Open conversation')}</button></div>` : '')
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', nameOf(e))
    box._back = target
    if (container) positionPop(box, target.getBoundingClientRect()); else place(box, target.getBoundingClientRect())
    const open = box.querySelector('[data-chat]'); if (open) open.onclick = () => { closePop(); app.shell.openWork(e.source, e.chat) }
    const change = box.querySelector('[data-edit]'); if (change) change.onclick = () => { closePop(); edit(e) }
    const del = box.querySelector('[data-delete]'); if (del) del.onclick = () => remove(e)
    box.querySelector('[data-close]').onclick = () => closePop(true)
    box.tabIndex = -1; box.focus() // the card has the keyboard: E, Delete and Esc act on it, Tab reaches its buttons
}

function showGroup(target, selected = null) {
    const group = groups[+target.dataset.group]
    if (!group) return
    closePop()
    $$('.pc-ev.sel').forEach((n) => n.classList.remove('sel'))
    target.classList.add('sel')
    target.setAttribute('aria-expanded', 'true')
    const box = el('div', 'pc-pop pc-group-pop')
    box._back = target
    box.tabIndex = -1
    box.setAttribute('role', 'dialog')
    const heading = `${categoryName(group.category)} · ${groupTime(group)} · ${entryCount(group.entries.length)}`
    let scroll = 0, index = -1
    const list = () => {
        chosen = null
        box.classList.remove('card')
        box._return = null
        box.setAttribute('aria-label', heading)
        box.innerHTML = `<div class="ph"><i class="sw ${esc(group.category)}"></i><b>${esc(heading)}</b><span class="pt">${ic('close', tt('关闭', 'Close'), { keys: 'Esc', attrs: 'data-close' })}</span></div>`
            + `<div class="pc-group-list">${group.entries.map((e, i) => `<button type="button" data-row="${i}" aria-label="${esc(label(e))}"><i class="sw ${cls(e)}"></i><time>${hm(date(e.start))}</time><b>${esc(nameOf(e))}</b>${e.outcome === 'waiting' ? `<small>${tt('待处理', 'Pending')}</small>` : mark(e)}<span aria-hidden="true">›</span></button>`).join('')}</div>`
        box.querySelector('[data-close]').onclick = () => closePop(true)
        const rows = box.querySelector('.pc-group-list')
        rows.onclick = (ev) => { const row = ev.target.closest('[data-row]'); if (row) detail(+row.dataset.row) }
        rows.oncontextmenu = (ev) => { const row = ev.target.closest('[data-row]'); if (row) entryMenu(ev, group.entries[+row.dataset.row], () => detail(+row.dataset.row)) }
        rows.onkeydown = (ev) => {
            const row = ev.target.closest('[data-row]')
            if (!row || !['ArrowDown', 'ArrowUp'].includes(ev.key)) return
            ev.preventDefault()
            const next = +row.dataset.row + (ev.key === 'ArrowDown' ? 1 : -1)
            rows.querySelector(`[data-row="${next}"]`)?.focus()
        }
        positionPop(box, target.getBoundingClientRect())
        rows.scrollTop = scroll
        const row = rows.querySelector(`[data-row="${index}"]`)
        if (row) row.focus({ preventScroll: true }); else box.focus()
    }
    const detail = (i) => {
        scroll = box.querySelector('.pc-group-list').scrollTop
        index = i
        box._return = list
        card(group.entries[i], target, box)
        box.querySelector('[data-back]').onclick = list
    }
    place(box, target.getBoundingClientRect())
    list()
    if (selected) {
        const i = group.entries.findIndex((e) => sameEntry(e, selected))
        if (i >= 0) {
            box.querySelector(`[data-row="${i}"]`).scrollIntoView({ block: 'nearest' })
            detail(i)
        }
    }
}

// The whole form ("More options", Edit, and Create from the keyboard).
function form({ title: name = '', start, end, kind = 'task', repeat = null, note = '', whose, edit: was = null }) {
    const a = date(start), b = date(end)
    const allDay = end - start >= DAY && a.getHours() === 0 && a.getMinutes() === 0
    const kinds = kindOptions(kind)
    const repeats = [
        { value: '', label: tt('不重复', 'Does not repeat') },
        { value: 'daily', label: tt('每天', 'Every day') },
        { value: 'weekly', label: tt('每周', 'Every week') },
    ]
    const repeated = repeats.find((o) => o.value === repeat) || repeats[0]
    const d = dialog(`<h5>${was ? tt('编辑', 'Edit') : tt('新建日程', 'New event')}</h5>
<label><span>${tt('标题', 'Title')}</span><input class="field" data-t value="${esc(name)}"></label>
<label><span>${tt('种类', 'Kind')}</span>${selectTriggerHtml({ cls: 'field', value: kind, label: word('calendar', kind), attrs: 'data-k' })}</label>
${was ? '' : partnerField()}
<label class="check"><input type="checkbox" data-all${allDay ? ' checked' : ''}><span>${tt('全天', 'All day')}</span></label>
<label><span>${tt('开始', 'Start')}</span><input class="field" type="${allDay ? 'date' : 'datetime-local'}" data-s value="${allDay ? local(a).slice(0, 10) : local(a)}"></label>
<label><span>${tt('结束', 'End')}</span><input class="field" type="${allDay ? 'date' : 'datetime-local'}" data-e value="${allDay ? local(plus(b, -1)).slice(0, 10) : local(b)}"></label>
<label><span>${tt('重复', 'Repeats')}</span>${selectTriggerHtml({ cls: 'field', value: repeated.value, label: repeated.label, attrs: 'data-r' })}</label>
<label><span>${tt('备注', 'Note')}</span><textarea class="field" data-n rows="2">${esc(note || '')}</textarea></label>
${was?.repeat ? `<p class="note">${allAtOnce(was, true)}</p>` : ''}
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('保存', 'Save')}</button></div>`)
    wireSelect(d.querySelector('[data-k]'), { options: kinds, value: kind })
    wireSelect(d.querySelector('[data-r]'), { options: repeats, value: repeated.value })
    const partner = wirePartner(d, whose)
    const all = d.querySelector('[data-all]'), s = d.querySelector('[data-s]'), f = d.querySelector('[data-e]')
    all.onchange = () => {
        // the same days, as whole days or with a time of day (a date alone is read as local midnight)
        const day = (text, fallback) => (text || local(fallback)).slice(0, 10)
        for (const [node, when] of [[s, day(s.value, a)], [f, day(f.value, b)]]) { node.value = ''; node.type = all.checked ? 'date' : 'datetime-local'; node.value = all.checked ? when : when + (node === s ? 'T09:00' : 'T10:00') }
    }
    d.querySelector('[data-no]').onclick = closeDialog
    // what the fields say; `lasts` in seconds
    const read = () => {
        const from = all.checked ? new Date(`${s.value}T00:00`) : new Date(s.value), to = all.checked ? plus(new Date(`${f.value}T00:00`), 1) : new Date(f.value)
        return { title: d.querySelector('[data-t]').value.trim() || tt('（无标题）', '(No title)'), kind: d.querySelector('[data-k]').value, at: secs(from), lasts: secs(to) - secs(from), repeat: d.querySelector('[data-r]').value || null, note: d.querySelector('[data-n]').value }
    }
    const before = read()
    press(d.querySelector('[data-default]'), async () => {
        const res = d.querySelector('.res'), { lasts, ...fields } = read()
        const wrong = (text, fix = '') => { res.innerHTML = `<span class="c-failed">✕ ${esc(text)}</span>${fix ? `<small class="fix">${esc(fix)}</small>` : ''}` }
        if (Number.isNaN(lasts)) return wrong(tt('开始和结束都要填。', 'Give both a start and an end.'))
        if (lasts <= 0) return wrong(tt('结束要晚于开始。', 'The end has to be after the start.'))
        if (!was) fields.until = fields.at + lasts
        else {
            // only what was changed; the time and the length of an entry that repeats are those of all its occurrences
            const retimed = fields.at !== before.at, again = was.repeat && fields.repeat === was.repeat
            for (const k of Object.keys(fields)) if (fields[k] === before[k]) delete fields[k]
            if (retimed && again) fields.at = timeFor(was, fields.at)
            if (lasts !== before.lasts) fields.until = endFor(was, lasts, fields.at)
            if (!Object.keys(fields).length) return closeDialog()
        }
        const identity = was ? was.source : partner()
        const r = await send(identity, { action: was ? 'update' : 'add', ...(was ? { id: was.id } : {}), ...fields })
        if (!r) return closeDialog()
        if (!r.ok) return wrong(r.error, r.fix)
        closeDialog()
        const back = () => {
            const at = timeBefore(was)
            return change(identity, { action: 'update', id: was.id, title: was.title, kind: was.kind, ...(fields.at === undefined ? {} : { at }), until: endFor(was, lastsOf(was), fields.at === undefined ? undefined : at), repeat: was.repeat || null, note: was.note || '' }, UNDONE())
        }
        done(r.data.result, SAVED(), was ? back : removed(identity))
    })
}

// ── the pointer: click a slot or drag out a stretch to create, drag an entry to move it, its lower edge to change its length ──
let dragging = null
function wirePointer(body) {
    const at = (x, y) => {
        // the day column and the minutes of the day under a point of the hour grid
        const cols = $$('.pc-col', body)
        const col = cols.find((c) => { const r = c.getBoundingClientRect(); return x >= r.left && x < r.right }) || (x < cols[0].getBoundingClientRect().left ? cols[0] : cols[cols.length - 1])
        const top = body.querySelector('.pc-grid').getBoundingClientRect().top
        return { col, day: +col.dataset.day / 1000, minutes: Math.max(0, Math.min(24 * 60, ((y - top) / HOUR) * 60)) }
    }
    const snap = (m) => Math.round(m / SNAP) * SNAP
    const ghost = (col, from, to, text) => {
        $$('.ghost', body).forEach((g) => g.remove())
        const g = el('div', 'pc-ev ghost', `<b>${esc(text)}</b><small>${hm(date(from))}–${hm(date(to))}</small>`)
        const day = +col.dataset.day / 1000
        g.style.top = pixels(day, from) + 'px'; g.style.height = Math.max(14, pixels(day, to) - pixels(day, from) - 2) + 'px'
        col.append(g)
        return g
    }
    // the empty place under the pointer: a day, or half an hour of the grid as an hour from it on
    const slot = (ev) => {
        const cell = ev.target.closest('.pc-month .cell, .pc-allday .cell')
        if (cell) { const day = +cell.dataset.day / 1000; return { start: day, end: secs(plus(date(day), 1)), cell } }
        if (!ev.target.closest('.pc-col')) return null
        const { col, day, minutes } = at(ev.clientX, ev.clientY), from = Math.floor(minutes / 30) * 30
        return { ...stretchAt(day, from, from + 60), col }
    }
    const createAt = ({ start, end, cell, col }) => {
        if (cell) return quick(start, end, cell.getBoundingClientRect(), cell.querySelector('.num'))
        return quick(start, end, ghost(col, start, end, tt('（无标题）', '(No title)')).getBoundingClientRect(), null)
    }
    body.addEventListener('contextmenu', (ev) => {
        if (ev.target.closest('.pc-group')) return groupMenu(ev, ev.target.closest('.pc-group'))
        const node = ev.target.closest('[data-key]')
        if (node) { const e = entryOf(node); return entryMenu(ev, e, () => (query ? locate(e) : card(e, nodeOf(e)))) }
        const free = slot(ev)
        if (!free) return
        ev.preventDefault()
        const when = date(free.start)
        menu(null, [{ label: free.cell ? tt(`在 ${dayOfYear(when)} 新建`, `New event on ${dayOfYear(when)}`) : tt(`在 ${hm(when)} 新建`, `New event at ${hm(when)}`), icon: 'plus', run: () => createAt(free) }],
            { point: { x: ev.clientX, y: ev.clientY }, label: tt('新建日程', 'New event') })
    })
    body.addEventListener('pointerdown', (ev) => {
        if (ev.button !== 0 || ev.target.closest('.pc-pop, .pc-group')) return
        const node = ev.target.closest('.pc-ev:not(.ghost)')
        const cell = ev.target.closest('.pc-month .cell, .pc-allday .cell')
        const inGrid = !!ev.target.closest('.pc-grid')
        const e = node ? entryOf(node) : null
        if (node && !e) return
        if (!node && !cell && !(inGrid && ev.target.closest('.pc-col'))) return
        if (ev.target.closest('.num, .more')) return
        if (!node && closedBy === ev) return
        try { body.setPointerCapture(ev.pointerId) } catch { /* no such pointer: nothing to hold */ }
        const d = dragging = { x: ev.clientX, y: ev.clientY, moved: false, e, node, cell, slot: node ? null : slot(ev),
            mode: e ? (ev.target.closest('.rs') ? 'size' : 'move') : cell ? 'cell' : 'new', from: inGrid ? at(ev.clientX, ev.clientY) : null, pointer: ev.pointerId }
        if (d.mode === 'move' && d.from) d.grab = d.from.minutes - Math.max(0, minutesAt(d.from.day, e.start))
        ev.preventDefault() // no text selection while dragging; the focus is given below
        if (node) node.focus({ preventScroll: true })
    })
    body.addEventListener('pointermove', (ev) => {
        const d = dragging
        if (!d || ev.pointerId !== d.pointer) return
        if (!d.moved && Math.hypot(ev.clientX - d.x, ev.clientY - d.y) < SLOP) return
        if (!d.moved) { d.moved = true; closePop(); if (d.e && !scheduled(d.e)) { dragging = null; return } body.classList.add('dragging'); if (d.node) d.node.classList.add('lifted') }
        if (view === 'month' || (d.e && whole(d.e))) {
            // by days: the cell under the pointer
            const cell = $$('.pc-month .cell, .pc-allday .cell', body).find((c) => { const r = c.getBoundingClientRect(); return ev.clientX >= r.left && ev.clientX < r.right && ev.clientY >= r.top && ev.clientY < r.bottom })
            $$('.cell.over', body).forEach((c) => c.classList.remove('over'))
            if (cell && d.mode === 'move') { cell.classList.add('over'); d.to = +cell.dataset.day / 1000 }
            return
        }
        if (!d.from) return
        // near the upper or lower edge of the hours, they scroll under the pointer; pressed there already, once it has gone on towards the edge
        const sc = body.querySelector('.pc-scroll'), box = sc.getBoundingClientRect(), under = sc.querySelector('.pc-top').getBoundingClientRect().bottom, step = SNAP / 60 * HOUR
        if (ev.clientY > Math.max(box.bottom - 24, d.y + step)) sc.scrollTop += 14; else if (ev.clientY < Math.min(under + 24, d.y - step)) sc.scrollTop -= 14
        const p = at(ev.clientX, ev.clientY)
        if (d.mode === 'new') {
            const a = snap(Math.min(d.from.minutes, p.minutes)), b = Math.max(a + SNAP, snap(Math.max(d.from.minutes, p.minutes)))
            Object.assign(d, stretchAt(d.from.day, a, b))
            ghost(d.from.col, d.start, d.end, tt('（无标题）', '(No title)'))
        } else if (d.mode === 'move') {
            d.start = timeAt(p.day, Math.max(0, Math.min(1440 - SNAP, snap(p.minutes - d.grab))), d.e.start); d.end = d.start + d.e.end - d.e.start
            ghost(p.col, d.start, Math.min(d.end, timeAt(p.day, 1440)), nameOf(d.e))
        } else if (d.mode === 'size') {
            d.start = d.e.start; d.end = Math.max(d.e.start + SNAP * 60, timeAt(d.from.day, snap(p.minutes), d.e.end))
            ghost(d.from.col, Math.max(d.start, d.from.day), d.end, nameOf(d.e))
        }
    })
    const finish = (ev) => {
        const d = dragging
        if (!d || ev.pointerId !== d.pointer) return
        dragging = null
        body.classList.remove('dragging')
        $$('.cell.over', body).forEach((c) => c.classList.remove('over'))
        if (d.node) d.node.classList.remove('lifted')
        if (ev.type === 'pointercancel') { $$('.ghost', body).forEach((g) => g.remove()); return }
        if (!d.moved) {
            // a click: an entry's card, or a new entry where there was none
            if (d.e) return card(d.e, d.node)
            return createAt(d.slot)
        }
        if (d.mode === 'new') { const g = body.querySelector('.ghost'); return quick(d.start, d.end, g ? g.getBoundingClientRect() : d.from.col.getBoundingClientRect(), null) }
        $$('.ghost', body).forEach((g) => g.remove())
        if (d.mode === 'move' && (view === 'month' || whole(d.e))) {
            if (d.to === undefined) return
            // to another day, at the same time of day
            const from = startOfDay(date(d.e.start)), shift = Math.round((d.to - secs(from)) / DAY)
            if (!shift) return
            return move(d.e, secs(plus(date(d.e.start), shift)))
        }
        if (d.start === undefined || (d.start === d.e.start && d.end === d.e.end)) return
        return d.mode === 'size' ? resize(d.e, d.end) : move(d.e, d.start)
    }
    body.addEventListener('pointerup', finish)
    body.addEventListener('pointercancel', finish)
    body.addEventListener('click', (ev) => { const target = ev.target.closest('.pc-group'); if (target) showGroup(target) })
    // the keyboard on an entry: Enter or Space opens its card
    body.addEventListener('keydown', (ev) => {
        const node = ev.target.closest && ev.target.closest('.pc-ev:not(.ghost)')
        if (!node || (ev.key !== 'Enter' && ev.key !== ' ')) return
        const e = entryOf(node)
        if (e) { ev.preventDefault(); card(e, node) }
    })
    body.addEventListener('focusin', (ev) => { const node = ev.target.closest && ev.target.closest('.pc-ev:not(.ghost)'); if (node) chosen = entryOf(node) || null })
}

// What can be done with an entry, at the pointer. `open`: how it is opened from where it was pressed.
function entryMenu(ev, e, open) {
    ev.preventDefault()
    menu(null, [{ label: tt('打开', 'Open'), icon: 'calendar', run: open },
        ...(scheduled(e) ? [{ label: tt('编辑', 'Edit'), icon: 'edit', run: () => { closePop(); edit(e) } }, '-', { label: tt('删除', 'Delete'), icon: 'trash', danger: true, run: () => remove(e) }] : [])],
    { point: { x: ev.clientX, y: ev.clientY }, label: nameOf(e) })
}
function groupMenu(ev, node) {
    ev.preventDefault()
    menu(null, [{ label: tt('打开', 'Open'), icon: 'calendar', run: () => showGroup($(`.pc-group[data-group="${node.dataset.group}"]`)) }],
        { point: { x: ev.clientX, y: ev.clientY }, label: node.getAttribute('aria-label') })
}

async function quota() {
    const whose = source, { quota: now } = (whose && await get('/api/agent/usage', { identity: whose })) || {}
    const box = $('.pc-budget')
    if (!box || whose !== source) return
    box.hidden = !now || now.limit == null
    if (box.hidden) return
    const text = quotaText(now)
    box.querySelector('i').style.width = `${now.left}%`
    box.querySelector('small').textContent = `${word('quota', 'left')} ${text.left}`
}

// ── moving around, and the keys ──
// The day a view goes to from `day`: `n` stretches on, or back.
export function stepped(view, day, n) {
    const d = new Date(day)
    if (view === 'day') d.setDate(d.getDate() + n)
    else if (view === 'week') d.setDate(d.getDate() + 7 * n)
    else if (view === 'month') d.setMonth(d.getMonth() + n, 1)
    else if (view === 'schedule') d.setDate(d.getDate() + LISTED * n)
    else d.setFullYear(d.getFullYear() + n)
    return startOfDay(d)
}
function step(n) { anchor = stepped(view, anchor, n); return load() }
function show(next, day = null) {
    view = next; prefs.set('calendar.view', view)
    if (day !== null) anchor = startOfDay(new Date(day))
    loaded = false; draw()
    return load()
}
function create() {
    // from the button or the keyboard: the next whole hour of the day in view (today, when it is in view)
    const [from, to] = range(), now = new Date()
    const day = now >= from && now < to ? startOfDay(now) : startOfDay(view === 'day' ? anchor : from)
    const start = timeAt(secs(day), Math.min(23, (day.getTime() === startOfDay(now).getTime() ? now.getHours() + 1 : 9)) * 60)
    form({ start, end: start + 3600 })
}
async function goTo() {
    const text = await ask({ title: tt('跳转到日期', 'Go to date'), label: tt('日期', 'Date'), value: local(anchor).slice(0, 10), yes: tt('跳转', 'Go'), placeholder: '2026-12-24' })
    if (!text) return
    const d = new Date(`${text}T00:00`)
    if (Number.isNaN(d.getTime())) return toast(tt('日期格式无效。', 'Invalid date.'), { error: true })
    anchor = startOfDay(d)
    return load()
}

function openFind() {
    const find = $('.pc-find')
    find.parentNode.classList.add('finding')
    find.focus(); find.select()
}
function closeFind() {
    const find = $('.pc-find')
    find.value = ''; query = ''; found = null
    find.blur()
    find.parentNode.classList.remove('finding')
}
// Esc: the small box first, then the search.
export function escape() {
    if (pop?._return) { pop._return(); return true }
    if (closePop(true)) return true
    const find = $('.pc-find')
    if (find && (query || document.activeElement === find)) { closeFind(); $('.pc-find-open').focus(); draw(); return true }
    return false
}
// What each of the calendar's shortcuts (keys.js, where: 'calendar') does.
export const KEYS = {
    'cal-day': () => show('day'), 'cal-week': () => show('week'), 'cal-month': () => show('month'), 'cal-year': () => show('year'), 'cal-schedule': () => show('schedule'),
    'cal-today': () => { anchor = startOfDay(new Date()); return load() },
    'cal-next': () => step(1), 'cal-previous': () => step(-1), 'cal-go': goTo, 'cal-create': create, 'cal-undo': undoLast,
    'cal-refresh': () => { found = null; return query && !broken ? search() : load() },
    'cal-search': openFind,
    'cal-open': () => { const node = chosen && nodeOf(chosen); if (node) card(chosen, node) },
    'cal-edit': () => {
        if (!chosen) return
        if (!scheduled(chosen)) return KEYS['cal-open']() // what was done is a record: its card is all there is
        const e = chosen; closePop()
        edit(e)
    },
    'cal-delete': () => {
        if (!chosen) return
        if (!scheduled(chosen)) return toast(tt('历史执行记录不可删除。', 'Completed history entries cannot be deleted.'))
        return remove(chosen)
    },
}

let closedBy = null // the press that closed a small box: it does not also make a new entry
// The day of an entry, with its card open. `e`: one of the calendar shown, or one that the host found (whose is `identity`).
export async function locate(e) {
    if (e.identity) e = { ...e, source: e.identity }
    closeFind()
    if (source && source !== e.source) selectSource(e.source)
    await show('day', e.start * 1000)
    const selected = entries.find((x) => sameEntry(x, e))
    const node = selected && nodeOf(selected)
    if (node) { node.scrollIntoView({ block: 'center' }); return card(selected, node) }
    const i = groups.findIndex((g) => g.entries.some((x) => sameEntry(x, e)))
    const group = i >= 0 && $(`.pc-group[data-group="${i}"]`)
    if (group) { group.scrollIntoView({ block: 'center' }); showGroup(group, e) }
}

export function actions(given, { blocked }) {
    app = given
    on('cal-create', create)
    on('cal-today', KEYS['cal-today'])
    on('cal-step', (n) => step(+n.dataset.arg))
    on('cal-month', (n) => { const d = new Date(anchor); d.setMonth(d.getMonth() + +n.dataset.arg, 1); anchor = startOfDay(d); return load() })
    on('cal-view', (n) => show(n.dataset.arg))
    on('cal-day', (n) => show('day', +n.dataset.arg))
    on('cal-month-open', (n) => show('month', +n.dataset.arg))
    on('cal-goto', (n) => { anchor = startOfDay(new Date(+n.dataset.arg)); return load() })
    on('cal-refresh', KEYS['cal-refresh'])
    on('cal-search', openFind)
    on('cal-hit', async (n) => {
        const e = found?.entries && entryOf(n)
        if (e) return locate(e)
    })
    // a press anywhere outside the small box closes it (except a themed menu opened from inside it)
    document.addEventListener('pointerdown', (ev) => {
        if (ev.target && typeof ev.target.closest === 'function' && ev.target.closest('.menu')) { closedBy = null; return }
        closedBy = pop && !pop.contains(ev.target) && closePop() ? ev : null
    }, true)
    // the calendar's own keys, while it is in view and nothing else has the keyboard
    document.addEventListener('keydown', (ev) => {
        if (!app || app.view !== 'calendar' || app.section || ev.ctrlKey || ev.metaKey || ev.altKey || ev.isComposing || ev.keyCode === 229 || blocked()) return
        const t = ev.target
        if (t && t.closest && t.closest('input:not([type="checkbox"]), textarea, select, [contenteditable]')) return // typing is typing
        const key = meant(ev, 'calendar')
        if (!key) return
        // Enter and Space on a button are the button's; in a small box only what acts on its entry
        if (key.id === 'cal-open' && ev.key === 'Enter') return
        if (pop && (!chosen || !['cal-edit', 'cal-delete'].includes(key.id))) return
        ev.preventDefault()
        KEYS[key.id]()
    })
}
