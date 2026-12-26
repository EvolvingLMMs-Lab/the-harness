// What an agent consists of, on its pages of Customize, to be read: the behavior tree with the
// blackboard beside it, and the memory. The host says when something changed (`refresh`).
import { esc, tt, when } from './i18n.js'
import { agent, failed } from './api.js'
import { empty, loading, mark, problem } from './ui.js'
import { icon } from './icons.js'
import { pageHeader } from './page-header.js'
import { actionText, directionText, itemsText, judgmentText, nested, readRecords, recordText, thresholdText, valueText, whatText, withLatest } from './agent_text.js'

const SEARCH_MS = 250

// One read at a time; what changes meanwhile is read once after it.
function reader(read) {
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

function put(box, html) {
    if (box._html === html) return
    box._html = html
    box.innerHTML = html
}

// ── the behavior tree and the blackboard ──
function judgmentHtml(judgment) {
    const items = itemsText(judgment.item).map(({ name, about }) => `<b>${esc(name)}</b>${about.map((one) => `<code>${esc(one)}</code>`).join('')}`)
    return `<li title="${esc(judgmentText(judgment))}">${items.join(`<span>${tt('或', 'or')}</span>`)}`
        + `<span>${esc(directionText(judgment.direction))}</span><b class="ag-num">${esc(thresholdText(judgment))}</b></li>`
}

function nodeHtml(node, state = '') {
    const action = actionText(node.action)
    const kind = node.kind === 'leaf' ? tt('叶', 'Leaf') : node.kind
    const head = `<span class="ag-kind">${esc(kind)}</span><code title="${esc(node.node)}">${esc(node.name)}</code>`
        + (action ? `<span class="ag-act">${esc(action.name)}</span>` : `<small>${node.nodes.length}</small>`)
        + (node.rewritten == null ? '' : mark(tt('已改写', 'Rewritten'))) + state
    const body = ((node.condition || []).length ? `<ul class="ag-judge">${node.condition.map(judgmentHtml).join('')}</ul>` : '')
        + (action && action.calls.length ? `<ol class="ag-calls">${action.calls.map((call) => `<li><code>${esc(call)}</code></li>`).join('')}</ol>` : '')
    if (!node.nodes.length) return `<li><div class="ag-node"><div class="ag-node-head">${head}</div>${body}</div></li>`
    return `<li><details data-node="${esc(node.node)}" open><summary class="ag-node-head">${icon('right', 12)}${head}</summary>${body}<ul class="ag-tree">${node.nodes.map((one) => nodeHtml(one)).join('')}</ul></details></li>`
}

export function treeHtml(nodes, rewrites = 0) {
    const root = nested(nodes), times = rewrites ? mark(tt(`改写 ${rewrites} 次`, `${rewrites} rewrite${rewrites === 1 ? '' : 's'}`)) : ''
    return root ? `<ul class="ag-tree ag-root">${nodeHtml(root, times)}</ul>` : empty(tt('空', 'Empty'), '')
}

// The items that the last tick was for are marked: `came` has their numbers.
export function blackboardHtml({ items = [], came = [] } = {}) {
    if (!items.length) return empty(tt('空', 'Empty'), '')
    return `<table class="ag-board"><thead><tr><th>${tt('条目', 'Item')}</th><th>${tt('对象', 'Object')}</th><th class="num">${tt('值', 'Value')}</th></tr></thead><tbody>`
        + items.map((item, at) => `<tr${came.includes(at) ? ' class="on"' : ''}><td>${esc(whatText(item.what))}${came.includes(at) ? ' ' + mark(tt('本次处理', 'This tick'), 'prop') : ''}</td>`
            + `<td>${item.object ? `<code>${esc(item.object)}</code>` : ''}</td><td class="num">${esc(valueText(item.what, item.value))}</td></tr>`).join('')
        + `</tbody></table>`
}

const VIEWS = {
    tree: { path: '/api/agent/behavior_tree', read: agent.behaviorTree, html: (got) => treeHtml(got.nodes, got.rewrites), name: () => tt('行为树', 'Behavior tree') },
    blackboard: { path: '/api/agent/blackboard', read: agent.blackboard, html: blackboardHtml, name: () => tt('黑板', 'Blackboard') },
}

let view = 'tree' // the one that was open last

export function mountTree(app, host, first = null) {
    if (first && VIEWS[first]) view = first
    const id = app.identity.id
    host.innerHTML = `<div class="ag-page">${pageHeader('', {
        tabLabel: tt('行为树', 'Behavior tree'),
        tabs: Object.entries(VIEWS).map(([key, one]) => `<button type="button" role="tab" data-view="${key}">${one.name()}</button>`).join(''),
    })}<div class="cu-body ag-body" tabindex="-1">${loading()}</div></div>`
    const root = host.firstElementChild, body = root.querySelector('.ag-body')
    const refresh = reader(async () => {
        const shown = view, one = VIEWS[shown]
        const got = await one.read(id)
        if (!root.isConnected || shown !== view) return
        if (!got) { if (body.dataset.view !== shown) put(body, problem(failed.get(one.path), { retry: 'agent-page-retry' })); return }
        const closed = new Set([...body.querySelectorAll('details:not([open])')].map((node) => node.dataset.node))
        const top = body.dataset.view === shown ? body.scrollTop : 0
        put(body, one.html(got))
        body.dataset.view = shown
        for (const node of body.querySelectorAll('details[data-node]')) if (closed.has(node.dataset.node)) node.open = false
        body.scrollTop = top
    })
    const tabs = [...root.querySelectorAll('[role="tab"]')]
    const choose = (key) => {
        view = key
        for (const tab of tabs) {
            const on = tab.dataset.view === key
            tab.classList.toggle('on', on)
            tab.setAttribute('aria-selected', String(on))
            tab.tabIndex = on ? 0 : -1
        }
        if (body.dataset.view !== key) { delete body.dataset.view; put(body, loading()) }
        return refresh()
    }
    for (const tab of tabs) {
        tab.onclick = () => choose(tab.dataset.view)
        tab.onkeydown = (e) => {
            const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key]
            if (!step) return
            e.preventDefault()
            const next = tabs[(tabs.indexOf(tab) + step + tabs.length) % tabs.length]
            next.focus()
            choose(next.dataset.view)
        }
    }
    choose(view)
    return { refresh, show: choose }
}

// ── the memory ──
const part = (name, summary, inside) => `<details data-part="${name}"><summary>${icon('right', 12)}${esc(summary)}</summary>${inside}</details>`

const cameHtml = ({ name, object, value }, named = true) => `${named || !object ? `${esc(name)} ` : ''}${object ? `<code>${esc(object)}</code> ` : ''}<span class="ag-num">${esc(value)}</span>`

const callHtml = ({ text, output, failed: why }) => `<li><code>${esc(text)}</code>${why ? `<span class="c-failed">${esc(why)}</span>` : ''}`
    + `${output ? `<pre tabindex="0">${esc(output)}</pre>` : ''}</li>`

export function recordHtml(record) {
    const { trigger, by, text, came, result } = recordText(record)
    const state = !trigger ? '' : result ? mark(result.state, result.tone) + (result.due ? mark(result.due, 'none') : '') : mark(tt('进行中', 'In progress'), 'prop')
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
