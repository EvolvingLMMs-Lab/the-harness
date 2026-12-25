// Settings › Budget (Identity): the 24-hour limit of the model and what is left of it, the pause of its
// world, and its workspaces.
import { esc, tt, language } from '../i18n.js'
import { get, post, agent } from '../api.js'
import { on, press, confirm, toggle, flash, row, mark, act, empty, lock } from '../ui.js'
import { quotaText, quotaLimit } from '../settings_logic.js'
import { stateText, whereOf } from '../workspaces.js'

export const identity = true
let c = null
let rows = []

const LIMIT = () => tt('24 小时上限', '24-hour limit')

// What of the quota changes by itself or by a change: the row below the limit.
function quotaRows(quota) {
    const text = quotaText(quota, language() === 'zh')
    const line = (name, value, more = '') => `<div class="sr"><div><b>${name}</b></div><div class="ctl"><span class="ro">${esc(value)}</span>${more}</div></div>`
    const fill = quota.limit == null ? '' : `<button type="button" class="b" data-quota-fill>${tt('补满', 'Fill up')}</button>`
    return line(tt('剩余', 'Left'), text.left, fill)
}

function quotaSection(quota) {
    const head = `<div class="lg">${tt('模型额度', 'Model quota')}</div>`
    if (!quota) return head + `<div class="sr"><div><b>${LIMIT()}</b></div><div class="ctl">${mark(tt('状态未知', 'Unknown'), 'none')}${act(tt('重试', 'Retry'), 'settings', 'budget')}</div></div>`
    return head
        + `<div class="sr" data-quota><div><b>${LIMIT()} (US$)</b></div><div class="ctl">`
        + `<input type="number" min="1" max="1000" step="1" data-quota-limit value="${quota.limit ?? ''}" placeholder="${tt('不限', 'No limit')}" aria-label="${LIMIT()} (US$)"></div></div>`
        + `<div data-quota-left>${quotaRows(quota)}</div>`
}

function wireQuota(ctx, pane) {
    const input = pane.querySelector('[data-quota-limit]')
    if (!input) return
    const left = pane.querySelector('[data-quota-left]')
    let kept = input.value
    const change = async (body, holder) => {
        const r = await post('/api/agent/usage', { identity: ctx.id, ...body })
        if (!r.ok) return flash(holder, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
        const quota = r.data.quota
        input.value = kept = String(quota.limit ?? '')
        left.innerHTML = quotaRows(quota)
        wireFill()
        flash(body.fill ? left.querySelector('.ctl') : holder, tt('已保存', 'Saved'))
        ctx.app.refresh()
    }
    const wireFill = () => press(left.querySelector('[data-quota-fill]'), (e) => change({ fill: true }, e.target.parentElement))
    input.onchange = () => {
        const holder = input.parentElement
        const limit = input.validity?.badInput ? undefined : quotaLimit(input.value)
        if (limit === undefined) return flash(holder, tt('请输入 1–1000，留空为不限', 'Enter 1–1000, or leave empty for no limit'), { error: true })
        if (String(limit ?? '') === kept) return
        return lock(input, change({ limit }, holder))
    }
    input.onkeydown = (e) => { if (e.key === 'Enter') input.blur() }
    wireFill()
}

export async function draw(ctx) {
    c = ctx
    const [life, usage, got] = await Promise.all([
        get('/api/agent/life', { identity: ctx.id }),
        get('/api/agent/usage', { identity: ctx.id }),
        agent.workspaces(ctx.id),
    ])
    const control = (attr, label, checked) => {
        const value = typeof checked === 'boolean' ? toggle(checked, label)
            : mark(tt('状态未知', 'Unknown'), 'none') + act(tt('重试', 'Retry'), 'settings', 'budget')
        return `<div class="sr" ${attr}><div><b>${label}</b></div><div class="ctl">${value}</div></div>`
    }
    rows = (got && got.workspaces) || []
    return ``
        + quotaSection(usage && usage.quota)
        + `<div class="lg">${tt('运行控制', 'Activity controls')}</div>`
        + control('data-life', tt('暂停此身份', 'Pause this identity'), life?.paused)
        + `<div class="lg">${tt('工作区', 'Workspaces')}</div>`
        + (rows.length ? rows.map((w) => row({
            title: esc(w.title),
            sub: esc(whereOf(w)),
            marks: mark(stateText(w) || tt('已连接', 'Connected'), stateText(w) ? 'prop' : 'eff'),
            actions: stateText(w) ? act(tt('连接', 'Connect'), 'workspaces-connect', w.workspace) : act(tt('断开', 'Disconnect'), 'workspaces-disconnect', w.workspace),
        })).join('')
            : empty(tt('空', 'Empty'), ''))
        + `<div class="btns"><button type="button" class="b" data-act="workspaces-folder">${tt('打开文件夹…', 'Open folder…')}</button><button type="button" class="b" data-act="workspaces-ssh">${tt('连接 SSH…', 'Connect SSH…')}</button></div>`
}

export function wire(ctx, pane) {
    wireQuota(ctx, pane)
    for (const t of pane.querySelectorAll('[data-life] .tog')) {
        t.onclick = () => {
            if (t.getAttribute('aria-busy') === 'true') return
            const pause = t.getAttribute('aria-checked') !== 'true'
            return lock(t, (async () => {
                if (pause && !await confirm({ title: tt('暂停此身份？', 'Pause this identity?'),
                    text: tt('发给它的消息会等到继续时才送达。', 'Messages to it wait until it goes on.'),
                    yes: tt('暂停', 'Pause') })) return
                const r = await post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: ctx.id })
                if (!r.ok) return flash(t.parentElement, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
                const checked = r.data.paused
                t.classList.toggle('on', checked)
                t.setAttribute('aria-checked', String(checked))
                flash(t.parentElement, tt('已保存', 'Saved'))
                ctx.app.refresh()
            })())
        }
    }
}

export function actions() {
    const at = () => ({ identity: c.id, onOpened: () => c.reload() })
    const of = (n) => rows.find((w) => w.workspace === n.dataset.arg)
    on('workspaces-folder', () => c.app.openWorkspaceFolder(at()))
    on('workspaces-ssh', () => c.app.openWorkspaceSsh(at()))
    on('workspaces-connect', (n) => c.app.reconnectWorkspace(of(n), at()))
    on('workspaces-disconnect', async (n) => { await c.app.disconnectWorkspace(of(n), { identity: c.id }); c.reload() })
}
