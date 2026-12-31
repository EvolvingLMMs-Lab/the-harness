// Settings › Budget & Autonomy (Identity): daily budget, reserve, unpriced call cap,
// autonomous mode, pause toggle, and connected workspaces with per-workspace autonomy.
import { esc, tt, pauseOwnLabel } from '../i18n.js'
import { get, post } from '../api.js'
import { on, dialog, closeDialog, press, confirm, said, toast, toggle, flash, row, mark, act, empty, lock } from '../ui.js'
import { isStalePartnerContext } from '../settings_logic.js'

export const identity = true
let activeCtx = null
const KIND = { folder: ['项目文件夹', 'Project folder'], browser: ['浏览器', 'Browser'], desktop: ['桌面', 'Desktop'] }
const kind = (k) => (KIND[k] ? tt(KIND[k][0], KIND[k][1]) : k)

function currentPartnerIdOf(reqCtx) {
    return (activeCtx && activeCtx.id) || (reqCtx && reqCtx.app && reqCtx.app.identity && reqCtx.app.identity.id) || ''
}

export async function draw(ctx) {
    activeCtx = ctx
    const partnerId = ctx.id
    const [life, got] = await Promise.all([
        get('/api/agent/life', { identity: partnerId }),
        ctx.get('/api/agent/places', { identity: partnerId }),
    ])
    const whoRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === partnerId)
    const retired = Boolean(whoRow && whoRow.moved)
    const readOnly = retired || ctx.canWriteIdentity === false
    const control = (attr, label, checked) => {
        const value = typeof checked === 'boolean'
            ? toggle(checked, label, readOnly ? 'disabled aria-disabled="true"' : '')
            : mark(tt('状态未知', 'Unknown'), 'none') + act(tt('重试', 'Retry'), 'settings', 'budget')
        return `<div class="sr${readOnly ? ' is-readonly' : ''}" ${attr}><div><b>${label}</b></div><div class="ctl">${value}</div></div>`
    }
    const places = ((got && got.places) || []).filter((p) => KIND[p.kind])
    const budgetAvailable = life && typeof life.budget_available === 'boolean'
        ? life.budget_available
        : (whoRow ? whoRow.budget_available !== false : true)
    if (!budgetAvailable && ctx.claim) {
        ctx.claim('agent.daily_budget'); ctx.claim('agent.reserve'); ctx.claim('agent.daily_calls')
    }
    const limitsRows = budgetAvailable
        ? [
            ctx.setting('agent.daily_budget', { unit: 'US$', showBounds: true, zeroHint: tt('0 = 不限', '0 = no limit'), disabled: readOnly }),
            ctx.setting('agent.reserve', { unit: 'US$', showBounds: true, zeroHint: tt('0 = 不预留', '0 = none'), disabled: readOnly }),
            ctx.setting('agent.daily_calls', { unit: tt('次/日', 'calls/day'), showBounds: true, zeroHint: tt('0 = 不限', '0 = no limit'), disabled: readOnly }),
        ].join('')
        : ''
    const limitsSection = budgetAvailable
        ? (limitsRows ? `<div class="lg">${tt('每日额度', 'Daily limits')}</div>${limitsRows}` : '')
        : `<div class="lg">${tt('每日额度', 'Daily limits')}</div>`
            + `<div class="sr" data-budget-unavailable><div><b>${tt('每日额度', 'Daily limits')}</b></div><div class="ctl">${mark(tt('不可用', 'Unavailable'), 'none')}</div></div>`
    return ``
        + limitsSection
        + `<div class="lg">${tt('运行控制', 'Activity controls')}</div>`
        + control('data-own-mode', pauseOwnLabel(), life?.paused_own)
        + control('data-life', tt('暂停此身份', 'Pause this identity'), life?.paused)
        + ctx.setting('agent.proactive', { disabled: readOnly })
        + ctx.setting('agent.stale_hours', { disabled: readOnly })
        + `<div class="lg">${tt('已连接的工作区', 'Connected workspaces')}</div>`
        + (places.length ? places.map((p) => row({
            title: esc(p.title || p.id),
            sub: esc([kind(p.kind), p.folder, p.single_body ? tt('单对话独占', 'one chat at a time') : ''].filter(Boolean).join(' · ')),
            marks: mark(p.online === false ? tt('离线', 'offline') : tt('已连接', 'connected'), p.online === false ? 'prop' : 'eff'),
            actions: act(tt('断开', 'Disconnect'), 'computer-disconnect', p.id, {
                danger: true,
                more: `data-title="${esc(p.title || p.id)}"${readOnly ? ' disabled aria-disabled="true"' : ''}`,
            }),
        }) + ctx.setting(`spaces.${p.id}.proactive`, {
            title: tt(`在“${p.title || p.id}”中自主运行`, `Autonomous mode in "${p.title || p.id}"`),
            disabled: readOnly,
        })).join('')
            : empty(tt('暂无已连接的工作区', 'No connected workspaces'), ''))
        + `<div class="btns">${Object.keys(KIND).map((k) => `<button type="button" class="b" data-act="computer-connect" data-arg="${k}"${readOnly ? ' disabled aria-disabled="true"' : ''}>＋ ${esc(kind(k))}</button>`).join('')}</div>`
}

function connect(what, reqCtx, reqPartnerId) {
    if (!reqCtx || reqCtx.canWriteIdentity === false) return
    const partnerName = reqCtx.name || reqPartnerId
    const d = dialog(`<h5>${tt('连接', 'Connect')} · ${esc(kind(what))} · ${esc(partnerName)}</h5>${what === 'folder' ? `<label><span>${tt('文件夹', 'Folder')}</span><input class="field" data-folder placeholder="~/code/project"></label>` : ''}
<label><span>${tt('名称', 'Name')}</span><input class="field" data-title value="${esc(kind(what))}"></label>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('连接', 'Connect')}</button></div>`)
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const folder = d.querySelector('[data-folder]')
        const r = await post('/api/agent/places', {
            identity: reqPartnerId,
            action: 'connect',
            kind: what,
            id: `${what}-${Date.now().toString(36)}`,
            title: d.querySelector('[data-title]').value,
            ...(folder ? { folder: folder.value } : {}),
        })
        if (!r.ok) { d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`; return }
        closeDialog()
        if (isStalePartnerContext(reqPartnerId, currentPartnerIdOf(reqCtx))) return
        toast(tt('已连接', 'Connected'))
        await reqCtx.app.refresh()
        if (!isStalePartnerContext(reqPartnerId, currentPartnerIdOf(reqCtx))) reqCtx.reload()
    })
}

export function wire(ctx, pane) {
    activeCtx = ctx
    const partnerId = ctx.id
    const whoRow = ((ctx.app && ctx.app.identities) || []).find((i) => i.id === partnerId)
    const readOnly = Boolean(whoRow && whoRow.moved) || ctx.canWriteIdentity === false
    if (readOnly) return
    const stale = () => (typeof ctx.isStale === 'function' ? ctx.isStale() : isStalePartnerContext(partnerId, currentPartnerIdOf(ctx)))
    for (const t of pane.querySelectorAll('[data-own-mode] .tog, [data-life] .tog')) {
        if (t.disabled) continue
        const autonomous = !!t.closest('[data-own-mode]')
        t.onclick = () => {
            if (t.disabled || t.getAttribute('aria-busy') === 'true') return
            const pause = t.getAttribute('aria-checked') !== 'true'
            return lock(t, (async () => {
                if (!autonomous && pause && !await confirm({ title: tt('暂停此身份？', 'Pause this identity?'),
                    text: tt('此身份的计划任务也将暂停。', 'Scheduled tasks for this identity will also pause.'),
                    yes: tt('暂停', 'Pause') })) return
                if (stale()) return
                const r = autonomous ? await post('/api/agent/own', { identity: partnerId, on: !pause })
                    : await post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: partnerId })
                if (stale()) return
                if (!r.ok) return flash(t.parentElement, r.error || tt('修改失败', 'Failed to update'), { error: true, fix: r.fix || '' })
                const checked = autonomous ? r.data.paused_own : r.data.paused
                t.classList.toggle('on', checked)
                t.setAttribute('aria-checked', String(checked))
                flash(t.parentElement, tt('已保存', 'Saved'))
                ctx.app.refresh()
            })())
        }
    }
}

export function actions() {
    on('computer-connect', (n) => {
        const reqCtx = activeCtx
        if (!reqCtx || reqCtx.canWriteIdentity === false) return
        return connect(n.dataset.arg, reqCtx, reqCtx.id)
    })
    on('computer-disconnect', async (n) => {
        const reqCtx = activeCtx
        if (!reqCtx || reqCtx.canWriteIdentity === false) return
        const reqPartnerId = reqCtx.id
        const partnerName = reqCtx.name || reqPartnerId
        const placeId = n.dataset.arg
        const placeTitle = n.dataset.title || placeId
        if (!(await confirm({
            title: tt(`断开工作区“${placeTitle}”（${partnerName}）？`, `Disconnect workspace "${placeTitle}" (${partnerName})?`),
            text: tt('将不再在此工作区执行任务；已有对话与记录会保留。', 'Tasks will no longer run here; existing chats and history are kept.'),
            yes: tt('断开', 'Disconnect'),
            danger: true,
        }))) return
        if (isStalePartnerContext(reqPartnerId, currentPartnerIdOf(reqCtx))) return
        const r = await post('/api/agent/places', { identity: reqPartnerId, action: 'disconnect', place: placeId })
        if (isStalePartnerContext(reqPartnerId, currentPartnerIdOf(reqCtx))) return
        if (!r.ok) return said(r)
        await reqCtx.app.refresh()
        if (!isStalePartnerContext(reqPartnerId, currentPartnerIdOf(reqCtx))) reqCtx.reload()
    })
}
