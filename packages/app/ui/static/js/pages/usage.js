// Customize › Usage: what was paid and what a plan covered, with what is left of the model's quota,
// daily activity chart, and tabbed breakdown (By chat / By model / By type) with search,
// sorting, hide-deleted filter, Top-N pagination, and click-to-open chat navigation.
import { esc, tt, usd, formatDuration, modelName, word } from '../i18n.js'
import { failed } from '../api.js'
import { $, on, empty, problem, radios, mark, selectTriggerHtml, wireSelect } from '../ui.js'
import { filterUsageRows, quotaText } from '../settings_logic.js'

export const identity = true
let c = null
let stretch = 'week'
let tab = 'chats'
let query = ''
let sortBy = 'calls'
let hideDeleted = false
let limit = 10
let lastUsage = null

const money = usd
const day = (iso) => { const [, m, d] = String(iso || '').split('-'); return m && d ? tt(`${+m}月${+d}日`, `${+m}/${+d}`) : iso }
const took = (seconds, calls = 0) => formatDuration(seconds, { calls })

function costCell(r) {
    if (r.cost_usd > 0) return money(r.cost_usd) + (r.plan_usd > 0 ? `<small>${tt('订阅内', 'in plan')} ${money(r.plan_usd)}</small>` : '')
    if (r.plan_usd > 0 || r.basis === 'plan') return mark(tt('订阅内', 'in plan'), 'eff') + (r.plan_usd > 0 ? `<small>${money(r.plan_usd)}</small>` : '')
    if (r.unknown_calls || r.basis === 'unpriced') return mark(tt('价格未知', 'price unknown'), 'prop')
    return r.calls ? mark(tt('本地', 'local'), 'none') : '<span class="dim">—</span>'
}

// The calls by who pays: none of those on this computer, and it is not known for some of the others.
const PAID = () => [['priced', tt('计费', 'Priced')], ['plan', tt('订阅内', 'In plan')], ['local', tt('本地', 'Local')], ['unknown', tt('价格未知', 'Price unknown')]]
const callsBy = (of) => ({ priced: of('priced') || 0, plan: of('plan') || 0, unknown: of('unknown') || 0, local: (of('unpriced') || 0) - (of('unknown') || 0) })
export const paidText = (calls) => { const by = callsBy((kind) => calls[kind]); return PAID().filter(([kind]) => by[kind]).map(([kind, name]) => `${by[kind]} ${name}`) }

function bars(days) {
    const top = Math.max(1, ...days.map((d) => d.calls || 0))
    const many = days.length > 10
    const every = Math.ceil(days.length / 7)
    return `<div class="chart">`
        + `<div class="legend"><span>${tt('每日调用', 'Daily calls')}</span>`
        + PAID().map(([kind, name]) => `<span><i class="b-${kind}"></i>${name}</span>`).join('') + `</div>`
        + `<div class="bars${many ? ' many' : ''}" role="img" aria-label="${tt('每日调用分布', 'Daily calls')}">`
        + `<span class="top">${top}</span>`
        + days.map((d, i) => {
            const total = d.calls || 0
            const h = total ? Math.max(4, Math.round((total / top) * 100)) : 0
            const seg = (n, cls) => (n ? `<i class="${cls}" style="flex:${n}"></i>` : '')
            const by = callsBy((kind) => d[`${kind}_calls`])
            const tip = [day(d.date), total, d.cost_usd > 0 ? money(d.cost_usd) : '', ...PAID().filter(([kind]) => by[kind]).map(([kind, name]) => `${by[kind]} ${name}`)].filter((one) => one !== '').join(' · ')
            const show = !many || i === 0 || i === days.length - 1 || i % every === 0
            return `<div class="col" title="${esc(tip)}"><div class="track"><div class="stack" style="height:${h}%">${PAID().map(([kind]) => seg(by[kind], `b-${kind}`)).join('')}</div></div><span${show ? '' : ' class="skip"'}>${esc(day(d.date))}</span></div>`
        }).join('') + `</div></div>`
}

function quotaCard(quota) {
    if (!quota) return ''
    const text = quotaText(quota)
    const name = quota.limit == null ? '' : `${word('quota', 'left')} · `
    return `<div class="kpi kpi-budget"><div class="kpi-top"><b>${esc(name ? text.left : text.limit)}</b>`
        + `<button type="button" class="lb" data-act="settings" data-arg="budget">${quota.limit == null ? tt('设上限', 'Set limit') : tt('调整', 'Edit')}</button></div>`
        + (name ? `<div class="meter compact"><i style="width:${quota.left}%"></i></div>` : '')
        + `<span>${name}${word('quota', 'limit')}${name ? ` ${esc(text.limit)}` : ''}</span></div>`
}

function rowLabel(u, r) {
    if (tab === 'chats') {
        const base = r.chat === 'main' ? word('branch', 'main') : (r.title || r.chat)
        return r.there === false ? `${base} ${tt('（已删）', '(deleted)')}` : base
    }
    if (tab === 'models') return modelName(r.model) || r.model || '—'
    const kinds = { learning: tt('学习', 'Learning'), task: tt('任务', 'Task'), skill: tt('技能', 'Skill'), title: tt('标题生成', 'Titles') }
    return (kinds[r.kind] || r.kind || '') + (r.title ? ` · ${r.title}` : '')
}

function renderBreakdown(u) {
    const chats = u.by_chat || []
    const models = u.by_model || []
    const tasks = u.by_task || []
    const raw = tab === 'chats' ? chats : tab === 'models' ? models : tasks
    const result = filterUsageRows(raw, {
        query,
        sortBy,
        hideDeleted: tab === 'chats' && hideDeleted,
        limit,
        labelOf: (r) => rowLabel(u, r),
    })

    const tabsHtml = `<div class="usage-tabs" role="tablist">`
        + `<button type="button" role="tab" aria-selected="${tab === 'chats'}" data-act="usage-tab" data-arg="chats">${tt('按对话', 'By chat')} <span>${chats.length}</span></button>`
        + `<button type="button" role="tab" aria-selected="${tab === 'models'}" data-act="usage-tab" data-arg="models">${tt('按模型', 'By model')} <span>${models.length}</span></button>`
        + `<button type="button" role="tab" aria-selected="${tab === 'tasks'}" data-act="usage-tab" data-arg="tasks">${tt('按任务', 'By type')} <span>${tasks.length}</span></button>`
        + `</div>`

    const sortOptions = [
        { value: 'calls', label: tt('按调用次数', 'Most calls') },
        { value: 'cost_usd', label: tt('按花费', 'Highest cost') },
        ...(tab !== 'models' ? [{ value: 'seconds', label: tt('按耗时', 'Longest time') }] : []),
        ...(tab === 'chats' ? [{ value: 'last', label: tt('按最近活跃', 'Most recent') }] : []),
    ]
    const curSort = sortOptions.find((o) => o.value === sortBy) || sortOptions[0]
    const toolbar = `<div class="usage-tools">`
        + `<input type="search" class="field usage-q" value="${esc(query)}" placeholder="${tt('筛选…', 'Filter…')}" aria-label="${tt('筛选', 'Filter')}">`
        + selectTriggerHtml({
            cls: 'field usage-sort',
            value: curSort.value,
            label: curSort.label,
            attrs: `aria-label="${esc(tt('排序', 'Sort'))}" data-sort-choices="${esc(JSON.stringify(sortOptions))}"`,
        })
        + (tab === 'chats' ? `<label class="usage-chk"><input type="checkbox" data-hide-deleted${hideDeleted ? ' checked' : ''}><span>${tt('隐藏已删', 'Hide deleted')}</span></label>` : '')
        + `</div>`

    const headCols = tab === 'models'
        ? [tt('模型', 'Model'), tt('调用', 'Calls'), tt('花费', 'Cost')]
        : [tab === 'chats' ? tt('对话', 'Chat') : tt('类型', 'Type'), tt('调用', 'Calls'), tt('用时', 'Time'), tt('花费', 'Cost')]

    const bodyRows = result.rows.map((r) => {
        const label = esc(rowLabel(u, r))
        const canOpen = tab === 'chats' && r.there !== false && r.chat && c && c.id === c.app.identity.id
        const firstCell = canOpen
            ? `<button type="button" class="usage-jump" data-act="usage-open-chat" data-arg="${esc(r.chat)}">${label}</button>`
            : `<span${r.there === false ? ' class="dim"' : ''}>${label}</span>`
        if (tab === 'models') {
            return `<tr><td>${firstCell}</td><td class="num">${r.calls}</td><td class="num">${costCell(r)}</td></tr>`
        }
        return `<tr><td>${firstCell}</td><td class="num">${r.calls}</td><td class="num">${esc(took(r.seconds, r.calls))}</td><td class="num">${costCell(r)}</td></tr>`
    }).join('')

    const tableHtml = result.rows.length
        ? `<table class="ut"><thead><tr>${headCols.map((h, i) => `<th${i ? ' class="num"' : ''}>${esc(h)}</th>`).join('')}</tr></thead><tbody>${bodyRows}</tbody></table>`
        + (result.more > 0 ? `<div class="usage-more"><button type="button" class="b" data-act="usage-more">${tt(`显示更多（剩余 ${result.more} 项）`, `Show more (${result.more} remaining)`)}</button></div>` : '')
        : empty(query ? tt('没有找到', 'Nothing found') : tt('空', 'Empty'))

    return `<div class="usage-breakdown" data-breakdown>${tabsHtml}${toolbar}${tableHtml}</div>`
}

export async function draw(ctx) {
    c = ctx
    const u = await ctx.get('/api/agent/usage', { identity: ctx.id, range: stretch })
    if (!u) return problem(failed.get('/api/agent/usage'), { title: tt('读不到用量', 'Failed to load usage'), retry: 'settings' })
    lastUsage = u
    const calls = u.calls || {}, days = u.days || [], today = u.today || {}
    const budgetAvailable = u.budget_available !== false && today.budget_available !== false
    const totalCostHtml = !budgetAvailable && !(Number(u.cost_usd) > 0)
        ? `<b class="dim">${tt('不可用', 'Unavailable')}</b>`
        : `<b>${money(u.cost_usd)}</b>`
    const tile = (value, name, more = []) => `<div class="kpi">${value}<span>${name}</span>${more.length ? `<ul>${more.map((one) => `<li>${esc(one)}</li>`).join('')}</ul>` : ''}</div>`
    const ranges = [['today', tt('今天', 'Today')], ['week', tt('近 7 天', 'Last 7 days')], ['month', tt('近 30 天', 'Last 30 days')]]
    return `<div class="uhead">`
        + `<span class="span">${u.start && u.end && u.start !== u.end ? `${esc(day(u.start))} – ${esc(day(u.end))}` : esc(day(u.start || ''))}</span>`
        + `<div class="seg" role="radiogroup" aria-label="${tt('时间范围', 'Time range')}">${ranges.map(([k, l]) => `<button type="button" role="radio" aria-checked="${stretch === k}" data-act="usage-range" data-arg="${k}">${esc(l)}</button>`).join('')}</div></div>`
        + `<div class="kpi-grid">`
        + tile(totalCostHtml, tt('已花费', 'Spent'), calls.unknown ? [tt(`另有 ${calls.unknown} 次价格未知`, `and ${calls.unknown} of unknown price`)] : [])
        + (calls.plan ? tile(`<b>${money(u.plan_usd)}</b>`, tt('订阅内，不另收费', 'In plan, not charged')) : '')
        + tile(`<b>${calls.total || 0}</b>`, tt('模型调用', 'Model calls'), paidText(calls))
        + tile(`<b>${esc(took(u.seconds, calls.total))}</b>`, tt('模型用时', 'Model time'))
        + quotaCard(u.quota)
        + `</div>`
        + (days.length ? bars(days) + renderBreakdown(u) : empty(tt('空', 'Empty')))
}

function updateBreakdownOnly() {
    const box = $('.pg-settings [data-breakdown]')
    if (!box || !lastUsage) return
    box.outerHTML = renderBreakdown(lastUsage)
    wireBreakdown($('.pg-settings .pane'))
}

function wireBreakdown(pane) {
    if (!pane) return
    const q = pane.querySelector('.usage-q')
    if (q) {
        q.oninput = () => {
            query = q.value
            limit = 10
            const pos = q.selectionStart
            updateBreakdownOnly()
            const next = $('.pg-settings .usage-q')
            if (next) { next.focus(); try { next.setSelectionRange(pos, pos) } catch {} }
        }
    }
    const s = pane.querySelector('.usage-sort')
    if (s) {
        let opts = []
        try { opts = JSON.parse(s.dataset.sortChoices || '[]') } catch { opts = [] }
        wireSelect(s, {
            options: opts,
            value: sortBy,
            onChange: (val) => { sortBy = val; limit = 10; updateBreakdownOnly() },
        })
    }
    const hd = pane.querySelector('[data-hide-deleted]')
    if (hd) hd.onchange = () => { hideDeleted = hd.checked; limit = 10; updateBreakdownOnly() }
}

export function wire(ctx, pane) {
    const seg = pane.querySelector('.uhead .seg')
    if (seg) radios(seg, (b) => { stretch = b.dataset.arg; limit = 10; ctx.reload() })
    wireBreakdown(pane)
}

export function actions(app) {
    on('usage-range', (n) => { stretch = n.dataset.arg; limit = 10; return c.reload() })
    on('usage-tab', (n) => { tab = n.dataset.arg; if (tab === 'models' && (sortBy === 'seconds' || sortBy === 'last')) sortBy = 'calls'; if (tab === 'tasks' && sortBy === 'last') sortBy = 'calls'; limit = 10; updateBreakdownOnly() })
    on('usage-more', () => { limit += 20; updateBreakdownOnly() })
    on('usage-open-chat', async (n) => { await app.openChat(n.dataset.arg) })
}
