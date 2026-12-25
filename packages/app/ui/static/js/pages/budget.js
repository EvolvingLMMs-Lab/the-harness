// Settings › Budget & Autonomy (Identity): the 24-hour limit of the model and what is left of it,
// autonomous mode, pause toggle, and connected workspaces with per-workspace autonomy.
import { esc, tt, pauseOwnLabel, language } from '../i18n.js'
import { get, post } from '../api.js'
import { on, dialog, closeDialog, press, confirm, said, toast, toggle, flash, row, mark, act, empty, lock } from '../ui.js'
import { quotaText, quotaLimit } from '../settings_logic.js'

export const identity = true
let c = null
const KIND = { folder: ['项目文件夹', 'Project folder'], browser: ['浏览器', 'Browser'], desktop: ['桌面', 'Desktop'] }
const kind = (k) => (KIND[k] ? tt(KIND[k][0], KIND[k][1]) : k)

const LIMIT = () => tt('24 小时上限', '24-hour limit')

// What of the quota changes by itself or by a change: the rows below the limit.
function quotaRows(quota) {
    const text = quotaText(quota, language() === 'zh')
    const line = (name, value, more = '') => `<div class="sr"><div><b>${name}</b></div><div class="ctl"><span class="ro">${esc(value)}</span>${more}</div></div>`
    const fill = quota.limit == null && !quota.refused ? '' : `<button type="button" class="b" data-quota-fill>${tt('补满', 'Fill up')}</button>`
    return line(tt('剩余', 'Left'), text.left, fill) + (text.provider ? line(tt('服务商', 'Provider'), text.provider) : '')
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
        ctx.get('/api/agent/places', { identity: ctx.id }),
    ])
    const control = (attr, label, checked) => {
        const value = typeof checked === 'boolean' ? toggle(checked, label)
            : mark(tt('状态未知', 'Unknown'), 'none') + act(tt('重试', 'Retry'), 'settings', 'budget')
        return `<div class="sr" ${attr}><div><b>${label}</b></div><div class="ctl">${value}</div></div>`
    }
    const places = ((got && got.places) || []).filter((p) => KIND[p.kind])
    return ``
        + quotaSection(usage && usage.quota)
        + `<div class="lg">${tt('运行控制', 'Activity controls')}</div>`
        + control('data-own-mode', pauseOwnLabel(), life?.paused_own)
        + control('data-life', tt('暂停此身份', 'Pause this identity'), life?.paused)
        + ctx.setting('agent.proactive')
        + ctx.setting('agent.stale_hours')
        + `<div class="lg">${tt('已连接的工作区', 'Connected workspaces')}</div>`
        + (places.length ? places.map((p) => row({
            title: esc(p.title || p.id),
            sub: esc([kind(p.kind), p.folder, p.single_body ? tt('单对话独占', 'one chat at a time') : ''].filter(Boolean).join(' · ')),
            marks: mark(p.online === false ? tt('离线', 'offline') : tt('已连接', 'connected'), p.online === false ? 'prop' : 'eff'),
            actions: act(tt('断开', 'Disconnect'), 'computer-disconnect', p.id, { danger: true }),
        }) + ctx.setting(`spaces.${p.id}.proactive`, { title: tt(`在“${p.title || p.id}”中自主运行`, `Autonomous mode in "${p.title || p.id}"`) })).join('')
            : empty(tt('暂无已连接的工作区', 'No connected workspaces'), ''))
        + `<div class="btns">${Object.keys(KIND).map((k) => `<button type="button" class="b" data-act="computer-connect" data-arg="${k}">＋ ${esc(kind(k))}</button>`).join('')}</div>`
}

function connect(what) {
    const d = dialog(`<h5>${tt('连接', 'Connect')} · ${esc(kind(what))}</h5>${what === 'folder' ? `<label><span>${tt('文件夹', 'Folder')}</span><input class="field" data-folder placeholder="~/code/project"></label>` : ''}
<label><span>${tt('名称', 'Name')}</span><input class="field" data-title value="${esc(kind(what))}"></label>
<div class="row"><span class="res" role="status"></span><button type="button" class="btn quiet" data-no>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-default>${tt('连接', 'Connect')}</button></div>`)
    d.querySelector('[data-no]').onclick = closeDialog
    press(d.querySelector('[data-default]'), async () => {
        const folder = d.querySelector('[data-folder]')
        const r = await post('/api/agent/places', { identity: c.id, action: 'connect', kind: what, id: `${what}-${Date.now().toString(36)}`, title: d.querySelector('[data-title]').value, ...(folder ? { folder: folder.value } : {}) })
        if (!r.ok) { d.querySelector('.res').innerHTML = `<span class="c-failed">✕ ${esc(r.error)}</span>${r.fix ? `<small class="fix">${esc(r.fix)}</small>` : ''}`; return }
        closeDialog(); toast(tt('已连接', 'Connected'))
        await c.app.refresh(); c.reload()
    })
}

export function wire(ctx, pane) {
    wireQuota(ctx, pane)
    for (const t of pane.querySelectorAll('[data-own-mode] .tog, [data-life] .tog')) {
        const autonomous = !!t.closest('[data-own-mode]')
        t.onclick = () => {
            if (t.getAttribute('aria-busy') === 'true') return
            const pause = t.getAttribute('aria-checked') !== 'true'
            return lock(t, (async () => {
                if (!autonomous && pause && !await confirm({ title: tt('暂停此身份？', 'Pause this identity?'),
                    text: tt('此身份的计划任务也将暂停。', 'Scheduled tasks for this identity will also pause.'),
                    yes: tt('暂停', 'Pause') })) return
                const r = autonomous ? await post('/api/agent/own', { identity: ctx.id, on: !pause })
                    : await post(pause ? '/api/agent/pause' : '/api/agent/resume', { identity: ctx.id })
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
    on('computer-connect', (n) => connect(n.dataset.arg))
    on('computer-disconnect', async (n) => {
        if (!(await confirm({ title: tt('断开此工作区？', 'Disconnect this workspace?'), text: tt('将不再在此工作区执行任务；已有对话与记录会保留。', 'Tasks will no longer run here; existing chats and history are kept.'), yes: tt('断开', 'Disconnect'), danger: true }))) return
        const r = await post('/api/agent/places', { identity: c.id, action: 'disconnect', place: n.dataset.arg })
        if (!r.ok) return said(r)
        await c.app.refresh(); c.reload()
    })
}
