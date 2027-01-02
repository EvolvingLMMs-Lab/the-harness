// The app's own update (/api/app/update). The desktop shell checks and downloads in the
// background; once an update is ready, a shell-level banner ("Restart to update to x.y.z") sits
// above all unified pages (dismissed, it stays in the More menu; the tray has it too) and
// Settings › About shows the version, the state and Check for updates. The click installs and
// restarts onto the active page; while the agent is at work it waits, or interrupts if the owner
// says so. A pip install is updated with `harness update`.
import { get, post } from './api.js'
import { esc, tt } from './i18n.js'
import { $, dialog, closeDialog, closeMenu, said, toast } from './ui.js'
import { icon } from './icons.js'
import { triggerContributionStarPrompt } from './star_prompt.js'

let st = null // the host's answer
let asked = false // the owner clicked Restart to update, and it has not happened yet
let timer = null
let checkingLocal = false
let lastError = ''
let checkInFlight = null

const readyVersion = () => (st && st.shell && st.shell.phase === 'ready' ? st.shell.version : null)
const windows = () => !!(st && st.shell && st.shell.os === 'windows')
const closesNote = () => tt('应用将短暂关闭并自动重启', 'The app will briefly close and reopen')

const realChat = (app) => (app && app.isDraft && app.isDraft() ? 'main' : app && app.chat)

function syncRailBadge(app) {
    if (typeof app?.syncRail === 'function') app.syncRail()
    else app?.shell?.syncApprovals?.()
}

export function classifyUpdateState(state = st, opts = {}) {
    const localChecking = opts.checkingLocal !== undefined ? Boolean(opts.checkingLocal) : checkingLocal
    const localError = opts.lastError !== undefined ? String(opts.lastError || '') : lastError
    const installer = (state && state.installer) || ''
    if (localChecking) {
        return { status: 'checking', version: null, detail: '', ready: false, installer }
    }
    if (localError) {
        return { status: 'error', version: null, detail: localError, ready: false, installer }
    }
    if (!state || typeof state !== 'object') {
        return { status: 'idle', version: null, detail: '', ready: false, installer: '' }
    }
    if (installer === 'pip') {
        const p = state.pip || {}
        if (p.error) return { status: 'error', version: p.version || null, detail: String(p.error), ready: false, installer: 'pip' }
        if (p.newer) return { status: 'available', version: p.version || null, detail: '', ready: false, installer: 'pip' }
        if (p.version) return { status: 'latest', version: p.version, detail: '', ready: false, installer: 'pip' }
        return { status: 'idle', version: null, detail: '', ready: false, installer: 'pip' }
    }
    const s = state.shell || {}
    if (s.phase === 'checking' || s.phase === 'downloading' || s.phase === 'installing') {
        return { status: 'checking', version: s.version || null, phase: s.phase, detail: '', ready: false, installer: installer || 'desktop' }
    }
    if (s.phase === 'ready') {
        return { status: 'available', version: s.version || null, phase: 'ready', detail: '', ready: true, installer: installer || 'desktop' }
    }
    if (s.phase === 'latest') {
        return { status: 'latest', version: s.version || null, phase: 'latest', detail: '', ready: false, installer: installer || 'desktop' }
    }
    if (s.phase === 'error') {
        return { status: 'error', version: s.version || null, phase: 'error', detail: String(s.error || ''), ready: false, installer: installer || 'desktop' }
    }
    return { status: 'idle', version: s.version || null, phase: s.phase || '', detail: '', ready: false, installer: installer || 'desktop' }
}

export function __setUpdateStateForTest({ state = null, checking = false, error = '' } = {}) {
    clearTimeout(timer)
    timer = null
    st = state
    asked = false
    checkingLocal = Boolean(checking)
    lastError = String(error || '')
    checkInFlight = null
}

export async function refresh(app) {
    const got = await get('/api/app/update', { chat: app.view === 'chat' ? realChat(app) : '' })
    if (got) {
        st = got
        lastError = ''
    } else if (asked) { installing(); return schedule(app) } // the host stopped: the shell is installing
    draw(app)
    syncRailBadge(app)
    if (st && st.contribution_milestone) void triggerContributionStarPrompt(st.contribution_milestone)
    if (asked && st && st.restart && (st.busy || []).length) waiting(app)
    else if (asked) installing()
    if (app.section === 'about') { const box = $('.pg-settings [data-upd-about]'); if (box) box.innerHTML = aboutState() }
    schedule(app)
}
function schedule(app) {
    clearTimeout(timer)
    const phase = st && st.shell ? st.shell.phase : ''
    const quick = asked || phase === 'checking' || phase === 'downloading' || (app && app.section === 'about')
    timer = setTimeout(() => refresh(app), quick ? 1000 : 60000)
    timer?.unref?.()
}
export function start(app) { refresh(app) }

// shell-level update banner visible across all unified pages
export function draw(app) {
    const box = $('.pg-upd'); if (!box) return
    const version = readyVersion()
    const show = version && st.dismissed !== version
    box.hidden = !show
    if (!show) { box.innerHTML = ''; return }
    box.innerHTML = `<button type="button" class="go" data-act="update-go">${icon('retry', 14)}<span>${esc(tt(`重启以更新到 ${version}`, `Restart to update to ${version}`))}</span></button>`
        + (windows() ? `<small>${esc(closesNote())}</small>` : '')
        + `<button type="button" class="x" data-act="update-hide" aria-label="${tt('收起到更多菜单', 'Move to More menu')}" data-tip="${tt('收起到更多菜单', 'Move to More menu')}">${icon('close', 12)}</button>`
}

// the identity menu's item (and rail-more badge indicator: truthy only while an update is ready/available)
export function menuItem(app) {
    const version = readyVersion()
    if (version) {
        return { label: tt(`重启以更新到 ${version}`, `Restart to update to ${version}`), icon: 'retry', run: () => restart(app) }
    }
    if (st && st.installer === 'pip' && st.pip && st.pip.newer) {
        const pv = st.pip.version || ''
        return {
            label: pv ? tt(`发现新版本 ${pv}`, `Update available: ${pv}`) : tt('发现新版本', 'Update available'),
            icon: 'retry',
            ...(pv ? { right: pv } : {}),
            run: () => check(app, { notify: true }),
        }
    }
    return null
}

// More menu item with 4-state distinction: checking / available / latest / error (+ idle)
export function moreMenuItem(app, opts = {}) {
    const info = classifyUpdateState(
        opts.state !== undefined ? opts.state : st,
        {
            checkingLocal: opts.checkingLocal !== undefined ? opts.checkingLocal : checkingLocal,
            lastError: opts.lastError !== undefined ? opts.lastError : lastError,
        },
    )
    if (info.status === 'checking') {
        return {
            icon: 'retry',
            label: tt('正在检查更新…', 'Checking for updates…'),
            right: tt('检查中', 'Checking'),
            disabled: true,
        }
    }
    if (info.status === 'available') {
        if (info.ready && info.version) {
            return {
                icon: 'retry',
                label: tt(`重启以更新到 ${info.version}`, `Restart to update to ${info.version}`),
                right: info.version,
                run: () => restart(app),
            }
        }
        return {
            icon: 'retry',
            label: info.version
                ? tt(`发现新版本 ${info.version}`, `Update available: ${info.version}`)
                : tt('发现新版本', 'Update available'),
            right: info.version || tt('有更新', 'Available'),
            run: () => check(app, { notify: true }),
        }
    }
    if (info.status === 'error') {
        return {
            icon: 'retry',
            label: tt('检查更新失败，重试', 'Update check failed — Retry'),
            right: tt('重试', 'Retry'),
            run: () => check(app, { notify: true }),
        }
    }
    if (info.status === 'latest') {
        return {
            icon: 'retry',
            label: tt('检查更新', 'Check for updates'),
            right: tt('已是最新', 'Up to date'),
            run: () => check(app, { notify: true }),
        }
    }
    return {
        icon: 'retry',
        label: tt('检查更新', 'Check for updates'),
        run: () => check(app, { notify: true }),
    }
}

export function restartTarget(app) {
    const page = app?.shell?.page || ''
    const inWork = page === 'work' || (!page && app?.view === 'chat')
    const chat = inWork ? (realChat(app) || 'main') : ''
    if (app?.section) {
        if (page === 'customize' && app.shell?.tab) return { chat: '', view: `customize:${app.shell.tab}` }
        return { chat, view: `settings:${app.section}` }
    }
    if (page === 'messages' || app?.view === 'messages') return { chat: '', view: 'messages' }
    if (page === 'moments' || app?.view === 'moments') return { chat: '', view: 'moments' }
    if (page === 'calendar' || app?.view === 'calendar') return { chat: '', view: 'calendar' }
    if (page === 'customize' || app?.view === 'customizations') {
        const tab = app?.shell?.tab || ''
        return { chat: '', view: tab ? `customize:${tab}` : 'customize' }
    }
    return { chat: realChat(app) || 'main', view: '' }
}

export async function restart(app, interrupt = false) {
    closeMenu()
    const { chat, view } = restartTarget(app)
    const r = await post('/api/app/update', { action: 'restart', chat, view, interrupt })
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

export async function check(app, { notify = false, postFn = post } = {}) {
    if (checkingLocal && checkInFlight) {
        if (notify) toast(tt('正在检查更新…', 'Checking for updates…'), { id: 'app-update-check' })
        return checkInFlight
    }
    checkingLocal = true
    lastError = ''
    if (notify) {
        toast(tt('正在检查更新…', 'Checking for updates…'), { id: 'app-update-check', persistent: true })
    }
    checkInFlight = (async () => {
        let r
        try {
            r = await postFn('/api/app/update', { action: 'check' })
        } catch (err) {
            r = { ok: false, error: (err && err.message) || tt('检查更新失败', 'Failed to check for updates') }
        } finally {
            checkingLocal = false
            checkInFlight = null
        }
        if (!r || !r.ok) {
            lastError = (r && r.error) || tt('检查更新失败', 'Failed to check for updates')
            syncRailBadge(app)
            if (notify) {
                toast(lastError, {
                    id: 'app-update-check',
                    error: true,
                    fix: (r && r.fix) || '',
                    action: { label: tt('重试', 'Retry'), run: () => check(app, { notify: true, postFn }) },
                })
            } else {
                said(r)
            }
            return r
        }
        st = r.data
        const info = classifyUpdateState(st)
        if (info.status === 'error') lastError = info.detail || tt('更新失败', 'Update failed')
        draw(app)
        const box = $('.pg-settings [data-upd-about]'); if (box) box.innerHTML = aboutState()
        syncRailBadge(app)
        schedule(app)
        if (notify) {
            if (info.status === 'error') {
                toast(tt('检查更新失败：', 'Update check failed: ') + (info.detail || ''), {
                    id: 'app-update-check',
                    error: true,
                    action: { label: tt('重试', 'Retry'), run: () => check(app, { notify: true, postFn }) },
                })
            } else if (info.status === 'available') {
                if (info.ready && info.version) {
                    toast(tt(`发现新版本 ${info.version}，重启即可更新`, `Update ${info.version} is ready to install`), {
                        id: 'app-update-check',
                        action: { label: tt('立即重启', 'Restart now'), run: () => restart(app) },
                    })
                } else if (info.installer === 'pip') {
                    toast(tt(`发现新版本 ${info.version || ''}，请在终端运行 the-harness update`, `Update ${info.version || ''} available; run the-harness update`), {
                        id: 'app-update-check',
                    })
                } else {
                    toast(tt(`发现新版本 ${info.version || ''}`, `Update ${info.version || ''} available`), {
                        id: 'app-update-check',
                    })
                }
            } else if (info.status === 'latest') {
                toast(info.version
                    ? tt(`已是最新版本（${info.version}）`, `Up to date (${info.version})`)
                    : tt('已是最新版本', 'Already up to date'), { id: 'app-update-check' })
            } else if (info.status === 'checking') {
                toast(tt('正在后台检查更新…', 'Checking for updates in background…'), { id: 'app-update-check' })
            } else {
                toast(tt('当前构建未启用自动更新', 'Automatic updates are not enabled in this build'), { id: 'app-update-check' })
            }
        }
        return r
    })()
    return checkInFlight
}

// while the agent is at work: what it waits for, and the choice to interrupt
function waiting(app) {
    const titles = Object.fromEntries((app.chats || []).map((c) => [c.chat, c.kind === 'main' ? tt('主对话', 'Main conversation') : c.title || c.chat]))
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

// Settings › About
function aboutState() {
    if (!st) return ''
    if (st.installer === 'pip') {
        const p = st.pip || {}
        const line = p.newer ? tt(`PyPI 上有 ${p.version}。`, `PyPI has ${p.version}.`) : p.version ? tt(`已是最新（PyPI：${p.version}）。`, `Up to date (PyPI: ${p.version}).`) : ''
        return `<p>${esc(line)} ${tt('通过 pip 安装的版本请在终端运行', 'Installed via pip; update by running')} <code>the-harness update</code>${tt('。', '.')}${p.error ? ` <span class="c-failed">${esc(p.error)}</span>` : ''}</p>`
    }
    const s = st.shell || {}
    const pct = s.total ? Math.round((s.got / s.total) * 100) : null
    const text = {
        checking: tt('正在检查…', 'Checking…'),
        downloading: tt(`正在下载 ${s.version || ''}${pct !== null ? ` · ${pct}%` : ''}`, `Downloading ${s.version || ''}${pct !== null ? ` · ${pct}%` : ''}`),
        ready: tt(`${s.version} 已下载并验证签名，重启即可更新。`, `${s.version} is downloaded and its signature verified; restart to update.`),
        latest: tt('已是最新。', 'Up to date.'),
        installing: tt('正在安装…', 'Installing…'),
        error: tt('更新失败：', 'The update failed: ') + (s.error || ''),
        off: tt('这个版本没有更新密钥，不检查更新。', 'This build has no updater key and does not check.'),
    }[s.phase] || (st.mode === 'none' ? tt('更新已关闭（app.update = none）。', 'Updates are off (app.update = none).') : '')
    const when = s.checked ? ` · ${tt('上次检查', 'last checked')} ${new Date(s.checked * 1000).toLocaleString()}` : ''
    return `<p>${esc(text)}<span style="color:var(--ar-dim)">${esc(when)}</span></p>`
        + `<div class="btns">${s.phase === 'ready' ? `<button type="button" class="b" data-act="update-go">${icon('retry', 14)}${esc(tt(`重启以更新到 ${s.version}`, `Restart to update to ${s.version}`))}</button>` : ''}`
        + `<button type="button" class="b" data-act="update-check"${st.mode === 'none' || ['checking', 'downloading', 'installing'].includes(s.phase) ? ' disabled' : ''}>${tt('检查更新', 'Check for updates')}</button></div>`
        + (s.phase === 'ready' && windows() ? `<p class="note">${esc(closesNote())}</p>` : '')
}
export async function about(app, setting) {
    st = (await get('/api/app/update', { chat: realChat(app) })) || st
    return `<div class="lg">${tt('更新', 'Updates')}</div>`
        + (st && st.installer === 'desktop' ? setting('app.update') + setting('app.agent_self_update') : '')
        + `<div data-upd-about>${aboutState()}</div>`
}
