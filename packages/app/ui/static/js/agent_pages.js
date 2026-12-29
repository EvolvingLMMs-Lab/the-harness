// The memory of an agent, on its page of Customize. The host says when something changed (`refresh`).
import { esc, tt, when, word } from './i18n.js'
import { agent, failed } from './api.js'
import { empty, loading, mark, problem, radios } from './ui.js'
import { icon } from './icons.js'
import { objectHtml, objectSaid } from './objects.js'
import { pageHeader } from './page-header.js'
import { doneText, readRecords, recordText, triggerName, withLatest, together } from './agent_text.js'

const SEARCH_MS = 250

// One read at a time; what changes meanwhile is read once after it.
export function reader(read) {
    let going = null, again = false
    return function refresh() {
        if (going) { again = true; return going }
        going = read().finally(() => {
            going = null
            if (again) { again = false; refresh() }
        })
        return going
    }
}

// Whether something else is there now.
export function put(box, html) {
    if (box._html === html) return false
    box._html = html
    box.innerHTML = html
    return true
}

const cameHtml = ({ name, object, value }, objects, named = true) => `${named || !object ? `${esc(name)} ` : ''}${object ? `${objectHtml(object, objects[object])} ` : ''}<span class="ag-num">${esc(value)}</span>`

const callHtml = ({ text, output, failed: why }) => `<li><code>${esc(text)}</code>${why ? `<span class="c-failed">${esc(why)}</span>` : ''}`
    + `${output ? `<pre tabindex="0">${esc(output)}</pre>` : ''}</li>`

const part = (name, inside) => `<h4>${esc(name)}</h4>${inside}`

// What the model wrote down. Opened: what it is about, and the time it was written in (`made`: undefined while that is read, null if it is not known).
// `objects`: what is known of those that the records name (objects.js).
export function rememberedHtml(record, { open = false, made, objects = {} } = {}) {
    const about = (record.about || []).filter((path) => path !== record.record)
    return recordRow(record, open, `<span class="ag-said">${esc(record.text)}</span>`, () =>
        (about.length ? part(tt('和什么有关', 'About'), `<p class="ag-about">${about.map((path) => objectHtml(path, objects[path])).join('')}</p>`) : '')
        + part(tt('哪次写的', 'Written during'), made === undefined ? loading() : made === null ? '<p>—</p>' : `<p class="ag-exp">${experience([made], objects, true)}</p>`))
}

// What became of it where several nodes did something: that one failed, or goes on, is said before that the others are done.
const outcome = (records) => {
    const results = records.map((record) => recordText(record).result), ended = results.filter(Boolean)
    return ended.find((one) => one.tone === 'failed') || (ended.length < results.length ? null : ended.find((one) => one.tone !== 'eff') || ended[0])
}

// What came, in a line: what was done then, and what became of it. `records`: one for each node that did something about it, the latest first.
function experience(records, objects, dated = false) {
    const [record] = records, { came } = recordText(record), result = outcome(records), done = doneText([...records].reverse().flatMap((one) => one.result?.calls || [])), name = triggerName(record.cause)
    const object = came.length === 1 && came[0].object, about = object ? objectSaid(object, objects[object]) : ''
    return `<b>${esc(name)}</b>${about ? (name.includes(about) ? '' : dated ? objectHtml(object, objects[object]) : `<span class="ag-of">${esc(about)}</span>`) : came.length > 1 ? `<span class="ag-num">${tt(`${came.length} 项`, `${came.length} items`)}</span>` : ''}`
        + (done ? `<span class="ag-did">${esc(done)}</span>` : '')
        + (result ? mark(result.state, result.tone) : mark(word('result', 'in progress'), 'prop')) + (dated ? `<time>${esc(when(record.time))}</time>` : '')
}

// What it went through. Opened: each thing that came, and by each node the calls as they were made.
export function experienceHtml(records, { open = false, objects = {} } = {}) {
    return recordRow(records.at(-1), open, experience(records, objects), () => {
        const { came } = recordText(records[0]), names = new Set(came.map((one) => one.name))
        return (came.length ? part(tt('到达', 'Came'), `<ul class="ag-calls">${came.map((one) => `<li>${cameHtml(one, objects, names.size > 1)}</li>`).join('')}</ul>`) : '')
            + [...records].reverse().map(recordText).map(({ by, result }) => part(tt('节点', 'Node'), `<code>${esc(by)}</code>`) + (result?.reason ? `<p class="c-failed">${esc(result.reason)}</p>` : '')
                + (result?.calls.length ? part(tt(`${result.calls.length} 次调用`, `${result.calls.length} call${result.calls.length === 1 ? '' : 's'}`), `<ol class="ag-calls">${result.calls.map(callHtml).join('')}</ol>`) : '')).join('')
    })
}

function recordRow(record, open, head, inside) {
    return `<li class="ag-rec${open ? ' on' : ''}" data-record="${esc(record.record)}"><button type="button" aria-expanded="${open}" data-ag-open="${esc(record.record)}">`
        + `<time title="${esc(new Date(record.time * 1000).toLocaleString())}">${esc(when(record.time, { day: false }))}</time><span class="ag-line">${head}</span>${icon('right', 12)}</button>`
        + `${open ? `<div class="ag-in">${inside()}</div>` : ''}</li>`
}

const dayOf = (time) => { const d = new Date(time * 1000); return tt(`${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`, d.toLocaleDateString('en', { year: 'numeric', month: 'short', day: 'numeric' })) }

export function recordsHtml(records, { open = new Set(), made = new Map(), objects = {} } = {}) {
    let day = ''
    return together(records).map((same) => {
        const record = same.at(-1), now = dayOf(record.time), head = now === day ? '' : `<li class="ag-day">${esc(now)}</li>`, how = { open: same.some((one) => open.has(one.record)), made: made.get(record.record), objects }
        day = now
        return head + ('text' in record ? rememberedHtml(record, how) : experienceHtml(same, how))
    }).join('')
}

const KINDS = () => [['text', tt('记住的', 'Remembered')], ['trigger', tt('经历', 'History')]]

export function mountMemory(app, host) {
    const id = app.identity.id
    host.innerHTML = `<div class="ag-page">${pageHeader(tt('记忆', 'Memory'))}`
        + `<div class="ag-tools"><div class="seg" role="radiogroup" aria-label="${tt('记忆', 'Memory')}">${KINDS().map(([kind, name], n) => `<button type="button" role="radio" aria-checked="${!n}" data-kind="${kind}">${name}</button>`).join('')}</div>`
        + `<input class="field" type="search" placeholder="${tt('搜索记忆…', 'Search memory…')}" aria-label="${tt('搜索记忆', 'Search memory')}"></div>`
        + `<div class="cu-body ag-body" tabindex="-1">${loading()}</div></div>`
    const root = host.firstElementChild, body = root.querySelector('.ag-body'), field = root.querySelector('input'), kinds = root.querySelector('.seg')
    const open = new Set(), made = new Map(), objects = {}
    let records = null, before = null, text = '', kind = 'text', asked = 0, more = false, wait = null
    const wanted = (mine) => root.isConnected && mine === asked
    const read = (mine, from) => readRecords((at) => agent.memory(id, { kind, text, before: at }), from, () => wanted(mine)).then((page) => { if (page) Object.assign(objects, page.objects); return page })
    function draw() {
        const top = body.scrollTop, at = document.activeElement?.closest?.('[data-ag-open]')?.dataset.agOpen
        if (put(body, records.length ? `<ol class="ag-records">${recordsHtml(records, { open, made, objects })}</ol>`
            + (before == null ? '' : `<div class="ag-more"><button type="button" class="b"${more ? ' disabled' : ''}>${more ? '<span class="spin"></span>' : ''}${tt('更早', 'Earlier')}</button></div>`)
            : empty(text ? tt('没有找到', 'Nothing found') : tt('空', 'Empty'), '')) && at) body.querySelector(`[data-ag-open="${CSS.escape(at)}"]`)?.focus({ preventScroll: true })
        body.scrollTop = top
        const button = body.querySelector('.ag-more button')
        if (button) button.onclick = earlier
    }
    // The first page, or what is new since: what was read before stays.
    const refresh = reader(async () => {
        const mine = asked, page = await read(mine)
        if (!wanted(mine)) return
        if (!page) { if (!records) put(body, problem(failed.get('/api/agent/memory'), { title: tt('读不到记忆', 'Failed to load the memory'), retry: 'agent-page-retry' })); return }
        const next = withLatest(records || [], page.records)
        if (!next.joined) before = page.before
        records = next.records
        draw()
    })
    async function earlier() {
        if (more || before == null) return
        more = true
        draw()
        const mine = asked, page = await read(mine, before)
        more = false
        if (!wanted(mine)) return
        if (page) {
            const known = new Set(records.map((one) => one.record))
            records = [...records, ...page.records.filter((one) => !known.has(one.record))]
            before = page.before
        }
        draw()
    }
    function again() {
        asked += 1
        records = before = null
        more = false
        put(body, loading())
        refresh()
    }
    body.onclick = async (e) => {
        const path = e.target.closest('[data-ag-open]')?.dataset.agOpen
        if (!path) return
        if (!open.delete(path)) open.add(path)
        draw()
        if (kind !== 'text' || !open.has(path) || made.has(path)) return
        const got = await agent.memory(id, { record: path })
        if (got) { made.set(path, got.made_in); Object.assign(objects, got.objects) }
        else open.delete(path)
        if (root.isConnected && records) draw()
    }
    body.onscroll = () => { if (records && body.scrollHeight - body.scrollTop - body.clientHeight < 200) earlier() }
    radios(kinds, (button) => {
        if (button.dataset.kind === kind) return
        kind = button.dataset.kind
        again()
    })
    field.oninput = () => {
        clearTimeout(wait)
        wait = setTimeout(() => { text = field.value.trim(); again() }, SEARCH_MS)
    }
    refresh()
    return { refresh }
}
