// The app's own update (/api/app/update). The desktop shell checks and downloads in the
// background; once an update is ready, "Restart to update to x.y.z" sits at the bottom of the left
// column (dismissed, it stays in the menu at the foot of the rail; the tray has it too) and
// Settings › About shows the version, the state and Check for updates. The click installs and
// restarts onto the same chat; while the agent is at work it waits, or interrupts if the owner
// says so. A pip install is updated with `harness update`.
import { get, post } from './api.js'
import { esc, tt, when as told, word } from './i18n.js'
import { $, dialog, closeDialog, closeMenu, said } from './ui.js'
import { icon } from './icons.js'

let st = null // the host's answer
let asked = false // the owner clicked Restart to update, and it has not happened yet
let timer = null
let checking = false, unasked = null // the owner asked to check: it is on its way, or the host could not be asked

const readyVersion = () => (st && st.shell && st.shell.phase === 'ready' ? st.shell.version : null)
const windows = () => !!(st && st.shell && st.shell.os === 'windows')
const closesNote = () => tt('应用将短暂关闭并自动重启', 'The app will briefly close and reopen')

export async function refresh(app) {
    const got = await get('/api/app/update', { chat: app.view === 'chat' ? app.chat : '' })
    if (got) st = got
    else if (asked) { installing(); return schedule(app) } // the host stopped: the shell is installing
    draw(app)
    if (asked && st && st.restart && (st.busy || []).length) waiting(app)
    else if (asked) installing()
    drawAbout()
    schedule(app)
}
function schedule(app) {
    clearTimeout(timer)
    const phase = st && st.shell ? st.shell.phase : ''
    const quick = asked || phase === 'checking' || phase === 'downloading' || app.section === 'about'
    timer = setTimeout(() => refresh(app), quick ? 1000 : 60000)
}
export function start(app) { refresh(app) }

// the bottom of the left column
export function draw(app) {
    const box = $('.pg-upd'); if (!box) return
    const version = readyVersion()
    const show = version && st.dismissed !== version
    box.hidden = !show
    if (!show) { box.innerHTML = ''; return }
    box.innerHTML = `<button type="button" class="go" data-act="update-go">${icon('retry', 14)}<span>${esc(state().label)}</span></button>`
        + `<button type="button" class="x" data-act="update-hide" aria-label="${tt('收起', 'Hide')}" data-tip="${tt('收起', 'Hide')}">${icon('close', 12)}</button>`
        + (windows() ? `<small>${esc(closesNote())}</small>` : '')
}

// Whether there is a version that is not installed yet.
export const isNews = () => ['found', 'ready'].includes(state().phase)
// The item of the menu at the foot of the rail: what can be done now, and under it where the update is.
export function menuItem(app) {
    const { phase, label, text, disabled } = state(), ready = phase === 'ready'
    const run = { ready: () => restart(app), found: () => app.openSettings('about') }[phase] || (() => check(app))
    return { label: phase === 'found' ? text : label, sub: ready || phase === 'found' ? '' : text, icon: 'retry', disabled, stays: !isNews(), run }
}

export async function restart(app, interrupt = false) {
    closeMenu()
    const view = app.view === 'calendar' ? 'calendar' : app.section ? `settings:${app.section}` : ''
    const r = await post('/api/app/update', { action: 'restart', chat: app.chat, view, interrupt })
    if (!r.ok) return said(r, tt('没有可安装的更新', 'No update is ready'))
    st = r.data; asked = true
    if ((st.busy || []).length && !interrupt) waiting(app)
    else installing()
    schedule(app)
}

export async function dismiss(app) {
    const r = await post('/api/app/update', { action: 'dismiss', version: readyVersion() })
    if (r.ok) st = r.data
    draw(app)
}

export async function cancel(app) {
    asked = false
    const r = await post('/api/app/update', { action: 'cancel' })
    if (r.ok) st = r.data
    closeDialog(); draw(app)
}

export async function check(app) {
    checking = true
    drawAbout()
    const r = await post('/api/app/update', { action: 'check' })
    checking = false
    unasked = r.ok ? null : r
    if (r.ok) st = r.data
    drawAbout()
    schedule(app)
}
let watching = null // whoever else shows where the update is
export function watch(changed) { watching = changed }
function drawAbout() {
    const box = $('.pg-settings [data-upd-about]')
    if (box) box.innerHTML = aboutState()
    watching?.()
}

// while the agent is at work: what it waits for, and the choice to interrupt
function waiting(app) {
    const titles = Object.fromEntries((app.chats || []).map((c) => [c.chat, c.kind === 'main' ? word('branch', 'main') : c.title || c.chat]))
    const rows = (st.busy || []).map((b) => (b.session ? tt('一个正在运行的会话', 'a running session')
        : `${b.identity === app.identity.id ? '' : esc(b.identity) + ' · '}${esc(titles[b.chat] || b.chat)}`))
    const body = `<h5>${tt('等待当前任务完成后更新', 'Waiting for current tasks to finish')}</h5>`
        + `<p>${tt('以下会话正在运行：', 'Active sessions:')} ${rows.join(tt('、', ', ')) || '—'}</p>`
        + `<p class="note">${tt('当前任务完成后将自动安装并重启；若立即中断，进行中的操作将被取消或状态未知。', 'Installs and restarts after current tasks finish; interrupting now cancels in-progress actions.')}</p>`
        + (windows() ? `<p class="note">${esc(closesNote())}</p>` : '')
        + `<div class="row"><span class="res"></span><button type="button" class="btn quiet" data-act="update-cancel">${tt('稍后更新', 'Later')}</button><button type="button" class="btn" data-act="update-interrupt">${tt('现在中断并更新', 'Interrupt and update now')}</button></div>`
    show(body, 'wait', { onClose: () => { if (asked && st && st.restart) cancel(app) } })
}
// The update's dialog; drawn again only when what it says changed, so the keyboard stays put.
function show(body, phase, options) {
    const open = $('.pg-layer .dlg[data-upd]')
    if (open && open._body === body) return
    const d = open || dialog(body, options)
    if (open) open.innerHTML = body
    d._body = body; d.dataset.upd = phase
}
function installing() {
    const s = (st && st.shell) || {}
    if (s.phase === 'downloading' && s.version) {
        const pct = s.total ? Math.round((s.got / s.total) * 100) : null
        const body = `<h5>${esc(tt(`正在下载最新版本 ${s.version}`, `Downloading latest ${s.version}`))}</h5>`
            + `<p>${esc(pct !== null ? tt(`已下载 ${pct}%，完成后自动安装并重启`, `Downloaded ${pct}%; installs and restarts automatically`) : tt('发现更新版本，下载完成后自动安装并重启', 'Newer release found; installing and restarting once downloaded'))}</p>`
        show(body, 'installing')
        return
    }
    const body = `<h5>${tt('正在安装更新', 'Installing the update')}</h5><p>${tt('安装完成后将自动重启', 'Restarts automatically once installed')}</p>`
    show(body, 'installing')
}

// Where the update is, for every place that shows it: {phase, version, text, failed, detail, act, label, disabled}. `act` is what can be done
// now, `label` what its button says, `detail` what a failure said. No phase: nothing was checked yet.
export function state() {
    const s = (st && st.shell) || {}, pip = (st && st.installer === 'pip' && st.pip) || null
    const phase = checking ? 'checking' : unasked ? 'error' : pip ? (pip.error ? 'error' : pip.newer ? 'found' : pip.version ? 'latest' : '') : !st ? '' : st.mode === 'none' ? 'off' : s.phase || ''
    const version = (pip ? pip.version : s.version) || '', pct = s.total ? ` · ${Math.round((s.got / s.total) * 100)}%` : ''
    const text = {
        checking: tt('检查中…', 'Checking…'), latest: tt('已是最新', 'Up to date'),
        found: tt(`有更新 ${version}`, `${version} is available`), ready: tt(`有更新 ${version}`, `${version} is available`),
        downloading: tt(`正在下载 ${version}${pct}`, `Downloading ${version}${pct}`), installing: tt('正在安装…', 'Installing…'),
        error: s.phase === 'error' && s.version ? tt('更新失败', 'The update failed') : tt('检查更新失败', 'Could not check for updates'), off: tt('已关闭', 'Off'),
    }[phase] || ''
    const failed = phase === 'error', ready = phase === 'ready'
    return {
        phase, version, text, failed, detail: failed ? (unasked && unasked.error) || (pip ? pip.error : s.error) || '' : '',
        act: ready ? 'update-go' : 'update-check',
        label: ready ? tt(`重启以更新到 ${version}`, `Restart to update to ${version}`) : failed ? tt('重试', 'Try again') : tt('检查更新', 'Check for updates'),
        disabled: ['checking', 'downloading', 'installing', 'off'].includes(phase),
    }
}

// Settings › About
export function aboutState() {
    const now = state(), checked = st && st.shell && st.shell.checked
    const when = checked && now.phase !== 'checking' ? tt(`上次检查 ${told(checked)}`, `Last checked ${told(checked)}`) : ''
    return `<div class="sr"><div><b>${tt('版本更新', 'Update')}</b>${when ? `<small>${esc(when)}</small>` : ''}</div>`
        + `<div class="ctl"><span class="${now.failed ? 'c-failed' : 'ro'}" role="status"${now.detail ? ` data-tip="${esc(now.detail)}"` : ''}>${esc(now.text)}</span>`
        + (now.phase === 'found' ? '<code>the-harness update</code>' : '')
        + `<button type="button" class="b" data-act="${now.act}"${now.disabled ? ' disabled' : ''}>${esc(now.label)}</button></div></div>`
        + (now.phase === 'ready' && windows() ? `<p class="note">${esc(closesNote())}</p>` : '')
}
export async function about(app, setting) {
    st = (await get('/api/app/update', { chat: app.chat })) || st
    return `<div class="lg">${tt('更新', 'Updates')}</div>`
        + `<div data-upd-about>${aboutState()}</div>`
        + (st && st.installer === 'desktop' ? setting('app.update') : '')
}
