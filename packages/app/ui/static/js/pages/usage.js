// Settings › Usage (Identity): KPI strip with today's budget prioritized at the top,
// daily activity chart, and tabbed breakdown (By chat / By model / By type) with search,
// sorting, hide-deleted filter, Top-N pagination, and click-to-open chat navigation.
import { esc, tt, usd, formatDuration, modelName } from '../i18n.js'
import { post, failed } from '../api.js'
import { $, on, dialog, closeDialog, press, toast, empty, problem, radios, mark, selectTriggerHtml, wireSelect } from '../ui.js'
import { filterUsageRows } from '../settings_logic.js'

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
    if (r.cost_usd > 0) return money(r.cost_usd) + (r.plan_usd > 0 ? `<small>+${money(r.plan_usd)}</small>` : '')
    if (r.plan_usd > 0 || r.basis === 'plan') return mark(tt('订阅', 'plan'), 'eff') + (r.plan_usd > 0 ? `<small>${money(r.plan_usd)}</small>` : '')
    if (r.basis === 'local') return mark(tt('本地', 'local'), 'none')
    return `<span class="dim">—</span>`
}

function bars(days) {
    const top = Math.max(1, ...days.map((d) => d.calls || 0))
    const many = days.length > 10
    const every = Math.ceil(days.length / 7)
    return `<div class="chart">`
        + `<div class="legend"><span>${tt('每日调用', 'Daily calls')}</span>`
        + `<span><i class="b-priced"></i>${tt('计费', 'Priced')}</span>`
        + `<span><i class="b-unpriced"></i>${tt('免费/本地', 'Unpriced')}</span>`
        + `<span><i class="b-plan"></i>${tt('订阅内', 'Plan')}</span></div>`
        + `<div class="bars${many ? ' many' : ''}" role="img" aria-label="${tt('每日调用分布', 'Daily calls')}">`
        + `<span class="top">${top}</span>`
        + days.map((d, i) => {
            const total = d.calls || 0
            const h = total ? Math.max(4, Math.round((total / top) * 100)) : 0
            const seg = (n, cls) => (n ? `<i class="${cls}" style="flex:${n}"></i>` : '')
            const tip = `${day(d.date)} · ${total}${d.cost_usd > 0 ? ` · ${money(d.cost_usd)}` : ''}${d.plan_calls ? ` · ${tt(`${d.plan_calls} 订阅`, `${d.plan_calls} plan`)}` : ''}`
            const show = !many || i === 0 || i === days.length - 1 || i % every === 0
            return `<div class="col" title="${esc(tip)}"><div class="track"><div class="stack" style="height:${h}%">${seg(d.priced_calls, 'b-priced')}${seg(d.unpriced_calls, 'b-unpriced')}${seg(d.plan_calls, 'b-plan')}</div></div><span${show ? '' : ' class="skip"'}>${esc(day(d.date))}</span></div>`
        }).join('') + `</div></div>`
}

function todayCard(t, budgetAvailable = true) {
    if (budgetAvailable === false || t.budget_available === false) {
        return `<div class="kpi kpi-budget"><div class="kpi-top"><b class="dim">${tt('不可用', 'Unavailable')}</b></div>`
            + `<span>${tt('今日额度', "Today's limit")}${t.calls ? ` · ${tt(`今日 ${t.calls} 次`, `${t.calls} today`)}` : ''}</span></div>`
    }
    const budget = Number(t.daily_budget) || 0
    const spent = Number(t.cost_usd) || 0
    const unpriced = Number(t.unpriced_calls) || 0
    const cap = Number(t.daily_calls) || 0
    if (budget > 0) {
        const pct = Math.min(100, Math.round((spent / budget) * 100))
        return `<div class="kpi kpi-budget"><div class="kpi-top"><b>${money(spent)} <small>/ ${money(budget)}</small></b><button type="button" class="lb" data-act="usage-raise">${tt('临时提额', 'Raise')}</button></div>`
            + `<div class="meter compact"><i style="width:${pct}%"></i></div>`
            + `<span>${tt('今日额度', "Today's limit")} · ${tt(`剩 ${money(t.left_usd)}`, `${money(t.left_usd)} left`)}${t.raised ? ` · ${tt('已提额', 'raised')}` : ''}</span></div>`
    }
    if (cap > 0) {
        const pct = Math.min(100, Math.round((unpriced / cap) * 100))
        return `<div class="kpi kpi-budget"><div class="kpi-top"><b>${unpriced} <small>/ ${cap}</small></b><button type="button" class="lb" data-act="settings" data-arg="budget">${tt('调整', 'Edit')}</button></div>`
            + `<div class="meter compact"><i style="width:${pct}%"></i></div>`
            + `<span>${tt('今日无计费调用', 'Unpriced calls today')}</span></div>`
    }
    return `<div class="kpi kpi-budget"><div class="kpi-top"><b>${tt('不限', 'Unlimited')}</b><button type="button" class="lb" data-act="settings" data-arg="budget">${tt('设上限', 'Set limit')}</button></div>`
        + `<span>${tt('今日额度', "Today's limit")} · ${tt(`今日 ${t.calls || 0} 次`, `${t.calls || 0} today`)}</span></div>`
}

function rowLabel(u, r) {
    if (tab === 'chats') {
        const base = r.chat === 'main' ? tt('主对话', 'Main conversation') : (r.title || r.chat)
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
        : empty(query ? tt('没有匹配项', 'No matching items') : tt('暂无记录', 'No entries'))

    return `<div class="usage-breakdown" data-breakdown>${tabsHtml}${toolbar}${tableHtml}</div>`
}

export async function draw(ctx) {
    c = ctx
    const u = await ctx.get('/api/agent/usage', { identity: ctx.id, range: stretch })
    if (!u) return problem(failed.get('/api/agent/usage'), { title: tt('无法加载用量数据', 'Failed to load usage'), retry: 'settings' })
    lastUsage = u
    const calls = u.calls || {}, days = u.days || [], today = u.today || {}
    const budgetAvailable = u.budget_available !== false && today.budget_available !== false
    const totalCostHtml = !budgetAvailable && !(Number(u.cost_usd) > 0)
        ? `<b class="dim">${tt('不可用', 'Unavailable')}</b>`
        : `<b>${money(u.cost_usd)}</b>`
    const split = [
        calls.priced ? tt(`${calls.priced} 计费`, `${calls.priced} priced`) : '',
        calls.plan ? tt(`${calls.plan} 订阅`, `${calls.plan} plan`) : '',
        calls.unpriced ? tt(`${calls.unpriced} 免费/本地`, `${calls.unpriced} unpriced`) : '',
    ].filter(Boolean).join(' · ')
    const ranges = [['today', tt('今天', 'Today')], ['week', tt('近 7 天', 'Last 7 days')], ['month', tt('近 30 天', 'Last 30 days')]]
    return `<div class="uhead">`
        + `<span class="span">${u.start && u.end && u.start !== u.end ? `${esc(day(u.start))} – ${esc(day(u.end))}` : esc(day(u.start || ''))}</span>`
        + `<div class="seg" role="radiogroup" aria-label="${tt('时间范围', 'Time range')}">${ranges.map(([k, l]) => `<button type="button" role="radio" aria-checked="${stretch === k}" data-act="usage-range" data-arg="${k}">${esc(l)}</button>`).join('')}</div></div>`
        + `<div class="kpi-grid">`
        + `<div class="kpi">${totalCostHtml}<span>${tt('总花费', 'Total cost')}${u.plan_usd > 0 ? ` · ${tt(`订阅折算 ${money(u.plan_usd)}`, `plan list ${money(u.plan_usd)}`)}` : ''}</span></div>`
        + `<div class="kpi"><b>${calls.total || 0}</b><span>${tt('模型调用', 'Model calls')}${split ? ` · ${esc(split)}` : ''}</span></div>`
        + `<div class="kpi"><b>${esc(took(u.seconds, calls.total))}</b><span>${tt('模型用时', 'Model time')}</span></div>`
        + todayCard(today, budgetAvailable)
        + `</div>`
        + (days.length ? bars(days) + renderBreakdown(u) : empty(tt('这段时间暂无模型调用', 'No model calls in this range')))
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

function raise() {
    const d = dialog(`<h5>${tt('临时提高今日额度', "Raise today's limit")}</h5>
<label><span>${tt('今日额度（美元）', "Today's limit (US$)")}</span><input class="field" data-dollars type="number" min="0" step="1" placeholder="20"></label>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('确定', 'Raise')}</button></div>`)
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const value = parseFloat(d.querySelector('[data-dollars]').value)
        const r = await post('/api/agent/usage', { identity: c.id, raise_today: value })
        if (!r.ok) { d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`; return }
        closeDialog(); toast(tt('已提高今日额度', "Today's limit raised")); c.reload()
    })
}

export function actions(app) {
    on('usage-range', (n) => { stretch = n.dataset.arg; limit = 10; return c.reload() })
    on('usage-tab', (n) => { tab = n.dataset.arg; if (tab === 'models' && (sortBy === 'seconds' || sortBy === 'last')) sortBy = 'calls'; if (tab === 'tasks' && sortBy === 'last') sortBy = 'calls'; limit = 10; updateBreakdownOnly() })
    on('usage-more', () => { limit += 20; updateBreakdownOnly() })
    on('usage-raise', raise)
    on('usage-open-chat', async (n) => { await app.openChat(n.dataset.arg) })
}
