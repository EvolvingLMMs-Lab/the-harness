// The memory of an agent, on its page of Customize. The host says when something changed (`refresh`).
import { esc, tt, when, word } from './i18n.js'
import { agent, failed } from './api.js'
import { empty, loading, mark, problem } from './ui.js'
import { icon } from './icons.js'
import { pageHeader } from './page-header.js'
import { readRecords, recordText, withLatest } from './agent_text.js'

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

const part = (name, summary, inside) => `<details data-part="${name}"><summary>${icon('right', 12)}${esc(summary)}</summary>${inside}</details>`

const cameHtml = ({ name, object, value }, named = true) => `${named || !object ? `${esc(name)} ` : ''}${object ? `<code>${esc(object)}</code> ` : ''}<span class="ag-num">${esc(value)}</span>`

const callHtml = ({ text, output, failed: why }) => `<li><code>${esc(text)}</code>${why ? `<span class="c-failed">${esc(why)}</span>` : ''}`
    + `${output ? `<pre tabindex="0">${esc(output)}</pre>` : ''}</li>`

export function recordHtml(record) {
    const { trigger, by, text, came, result } = recordText(record)
    const state = !trigger ? '' : result ? mark(result.state, result.tone) + (result.due ? mark(result.due, 'none') : '') : mark(word('result', 'in progress'), 'prop')
    const names = [...new Set(came.map((one) => one.name))]
    const arrived = came.length > 1
        ? part('came', `${names.join(tt('、', ', '))} · ${came.length}`, `<ul class="ag-calls">${came.map((one) => `<li>${cameHtml(one, names.length > 1)}</li>`).join('')}</ul>`)
        : came.map((one) => `<p>${cameHtml(one)}</p>`).join('')
    const calls = result && result.calls.length
        ? part('calls', tt(`${result.calls.length} 次调用`, `${result.calls.length} call${result.calls.length === 1 ? '' : 's'}`), `<ol class="ag-calls">${result.calls.map(callHtml).join('')}</ol>`) : ''
    return `<li class="ag-rec" data-record="${esc(record.record)}"><time title="${esc(new Date(record.time * 1000).toLocaleString())}">${esc(when(record.time, { day: false }))}</time><div>`
        + `<div class="ag-rec-head">${trigger ? `<code>${esc(by)}</code>` : `<b>${esc(by)}</b>`}${state}</div>`
        + (text ? `<p>${esc(text)}</p>` : '') + arrived + (result && result.reason ? `<p class="c-failed">${esc(result.reason)}</p>` : '') + calls + `</div></li>`
}

const dayOf = (time) => { const d = new Date(time * 1000); return tt(`${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`, d.toLocaleDateString('en', { year: 'numeric', month: 'short', day: 'numeric' })) }

export function recordsHtml(records) {
    let day = ''
    return records.map((record) => {
        const now = dayOf(record.time), head = now === day ? '' : `<li class="ag-day">${esc(now)}</li>`
        day = now
        return head + recordHtml(record)
    }).join('')
}

export function mountMemory(app, host) {
    const id = app.identity.id
    host.innerHTML = `<div class="ag-page">${pageHeader(tt('记忆', 'Memory'))}`
        + `<div class="ag-tools"><input class="field" type="search" placeholder="${tt('搜索记忆…', 'Search memory…')}" aria-label="${tt('搜索记忆', 'Search memory')}"></div>`
        + `<div class="cu-body ag-body" tabindex="-1">${loading()}</div></div>`
    const root = host.firstElementChild, body = root.querySelector('.ag-body'), field = root.querySelector('input')
    let records = null, before = null, text = '', asked = 0, more = false, wait = null
    const wanted = (mine) => root.isConnected && mine === asked
    const read = (mine, from) => readRecords((at) => agent.memory(id, { text, before: at }), from, () => wanted(mine))
    function draw() {
        const key = (node) => `${node.closest('[data-record]').dataset.record} ${node.dataset.part}`
        const open = new Set([...body.querySelectorAll('details[open]')].map(key))
        const top = body.scrollTop
        put(body, records.length ? `<ol class="ag-records">${recordsHtml(records)}</ol>`
            + (before == null ? '' : `<div class="ag-more"><button type="button" class="b"${more ? ' disabled' : ''}>${more ? '<span class="spin"></span>' : ''}${tt('更早', 'Earlier')}</button></div>`)
            : empty(text ? tt('没有匹配的记录', 'No matching records') : tt('空', 'Empty'), ''))
        for (const node of body.querySelectorAll('details')) if (open.has(key(node))) node.open = true
        body.scrollTop = top
        const button = body.querySelector('.ag-more button')
        if (button) button.onclick = earlier
    }
    // The first page, or what is new since: what was read before stays.
    const refresh = reader(async () => {
        const mine = asked, page = await read(mine)
        if (!wanted(mine)) return
        if (!page) { if (!records) put(body, problem(failed.get('/api/agent/memory'), { retry: 'agent-page-retry' })); return }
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
    body.onscroll = () => { if (records && body.scrollHeight - body.scrollTop - body.clientHeight < 200) earlier() }
    field.oninput = () => {
        clearTimeout(wait)
        wait = setTimeout(() => {
            text = field.value.trim()
            asked += 1
            records = before = null
            more = false
            put(body, loading())
            refresh()
        }, SEARCH_MS)
    }
    refresh()
    return { refresh }
}
