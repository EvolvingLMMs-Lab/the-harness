// The left column of the workspace: the conversation with the agent and its branches, the workspaces, and the
// conversations and groups on connected platforms, which are read here. After Hermes Desktop's session
// list ("Sessions & profiles", the left sidebar): the search looks in titles and in what was said (the host does it).
import { esc, tt, when, word } from './i18n.js'
import { agent, failed } from './api.js'
import { $, $$, ask, ic, on, menu, overlayHost, rowMenus, said, toast, loading, empty, problem, copy } from './ui.js'
import { icon } from './icons.js'
import { prefs } from './prefs.js'
import * as keys from './keys.js'
import * as consent from './consent.js'
import { titleOf } from './branches.js'
import { renderAvatarHtml } from './avatars.js'
import { isRemote, moveBy, reorder, stateText, whereOf } from './workspaces.js'

// Milliseconds after the last key before the host is asked to search.
const SEARCH_MS = 200
const DRAG_THRESHOLD = 5

let q = '' // what the search field holds
let found = null // the host's answer for the search; null while it is read
let searching = null
let activeDrag = null // pointer-based drag session of a workspace
let deferredDrawApp = null // redraw deferred until drag finishes
let suppressNextClick = false
let shownWorkspaces = [] // their paths, as they are drawn

const DEFAULT_VIEW = { sortChats: 'updated', sortWorkspaces: 'custom', filter: 'all' }
const viewPrefs = () => ({ ...DEFAULT_VIEW, ...(prefs.get('side.view', {}) || {}) })
function setViewPref(patch) {
    prefs.set('side.view', { ...viewPrefs(), ...patch })
}
const hasCustomView = () => { const v = viewPrefs(); return Object.keys(DEFAULT_VIEW).some((key) => v[key] !== DEFAULT_VIEW[key]) }

export const title = titleOf
// The partner that a conversation is with, if it is not the one whose list this is.
export const partnerOf = (app, c) => (c.place === 'harness' && c.thing?.startsWith('private:') && app.identities.find((one) => one.id === c.thing.slice('private:'.length))) || null

export function frameHtml() {
    return `<aside class="pg-side" aria-label="${tt('导航', 'Navigation')}">
  <div class="pg-top">
    ${ic('sidebar', tt('收起左栏', 'Hide sidebar'), { act: 'side-toggle', keys: keys.keysOf('sidebar') })}
    ${ic('arrowLeft', tt('上一个对话', 'Back'), { act: 'nav-back', keys: keys.keysOf('nav-back'), cls: 'nav-back', attrs: 'disabled' })}
    ${ic('arrowRight', tt('下一个对话', 'Forward'), { act: 'nav-forward', keys: keys.keysOf('nav-forward'), cls: 'nav-fwd', attrs: 'disabled' })}
    <span class="grow"></span>
    ${ic('search', tt('搜索对话', 'Search chats'), { act: 'chats-search', keys: keys.keysOf('search-chats'), cls: 'search-btn', attrs: 'aria-pressed="false"' })}
  </div>
  <input class="pg-find${q ? ' on' : ''}" type="search" value="${esc(q)}" placeholder="${tt('搜索标题和内容', 'Search titles and messages')}" aria-label="${tt('搜索对话', 'Search chats')}">
  <nav class="pg-list" aria-label="${tt('工作区与对话', 'Workspaces and conversations')}">${loading()}</nav>
  <div class="pg-foot"><div class="pg-upd" hidden></div></div>
</aside>`
}

// What the list asks the host for besides the conversations themselves.
export const query = () => (q ? { q } : null)
export function results(app, answer) {
    found = answer ? answer.chats || [] : found
    draw(app)
}
export function mount(app) {
    const field = $('.pg-find'), list = $('.pg-list')
    field.oninput = () => {
        q = field.value.trim()
        found = null
        clearTimeout(searching)
        searching = setTimeout(() => app.refreshList(), SEARCH_MS)
        draw(app)
    }
    // the keyboard in the list: arrows move between its rows, Alt+arrows move a workspace
    list.addEventListener('keydown', (e) => {
        const step = { ArrowUp: -1, ArrowDown: 1 }[e.key]
        if (!step || e.isComposing || e.ctrlKey || e.metaKey) return
        const workspace = e.target.closest('.pg-ws')
        if (e.altKey) {
            if (!workspace) return
            e.preventDefault()
            moveWorkspace(app, workspace.dataset.workspace, step, { refocus: true })
            return
        }
        const rows = $$('.pg-chat, .ws-tog', list), at = rows.indexOf(e.target.closest('.pg-chat, .ws-tog'))
        if (at < 0) return
        e.preventDefault()
        rows[at + step]?.focus()
    })
    mountWorkspaceDrag(list, app)
    rowMenus(list, '.pg-row', (row) => chatItems(app, row.dataset.chat))
    rowMenus(list, '.pg-ws', (row) => workspaceItems(app, row.dataset.workspace))
}
export function actions(app) {
    on('chats-search', () => toggleSearch(app))
    on('chats-filter', (n) => filterMenu(app, n))
    on('chats-filter-reset', () => { prefs.set('side.view', { ...DEFAULT_VIEW }); draw(app) })
    on('chats-retry', async () => {
        if (failed.get('/api/agent/chats')?.code === 'no_life') {
            const r = await agent.recover(app.identity?.id)
            if (!r.ok) said(r)
            else if (r.data?.recovered) toast(tt('服务已恢复', 'Service recovered'))
        }
        await app.refreshList()
    })
    on('chat-menu', (n) => menu(n, chatItems(app, n.dataset.arg)))
    on('workspace-menu', (n) => menu(n, workspaceItems(app, n.dataset.arg)))
}

const activeChatOf = (app) => (app.view === 'chat' && !app.section ? app.chat : null)

async function markAllRead(app, items) {
    for (const c of items) c.unread = 0
    draw(app)
    await Promise.all(items.map((c) => agent.opened(app.identity.id, c.chat)))
    await app.refreshList()
}

function filterMenu(app, anchor) {
    const v = viewPrefs()
    const pick = (patch) => () => { setViewPref(patch); draw(app) }
    const unread = app.chats.filter((c) => c.unread && c.chat !== activeChatOf(app))
    menu(anchor, [
        { head: tt('对话排序', 'Sort Conversations') },
        { label: tt('最近更新', 'Last Updated'), checked: v.sortChats === 'updated', run: pick({ sortChats: 'updated' }) },
        { label: tt('创建时间', 'Created'), checked: v.sortChats === 'created', run: pick({ sortChats: 'created' }) },
        { label: tt('标题名称', 'Title'), checked: v.sortChats === 'title', run: pick({ sortChats: 'title' }) },
        { head: tt('工作区排序', 'Sort Workspaces') },
        { label: tt('默认顺序', 'Custom Order'), checked: v.sortWorkspaces === 'custom', run: pick({ sortWorkspaces: 'custom' }) },
        { label: tt('名称排序', 'Name'), checked: v.sortWorkspaces === 'name', run: pick({ sortWorkspaces: 'name' }) },
        { head: tt('筛选', 'Filter') },
        { label: tt('全部对话', 'All'), checked: v.filter === 'all', run: pick({ filter: 'all' }) },
        { label: tt('仅未读', 'Unread'), checked: v.filter === 'unread', run: pick({ filter: 'unread' }) },
        { label: word('step', 'working'), checked: v.filter === 'busy', run: pick({ filter: 'busy' }) },
        ...(hasCustomView() ? ['-', { label: tt('重置筛选与排序', 'Reset filters'), icon: 'retry', run: () => { prefs.set('side.view', { ...DEFAULT_VIEW }); draw(app) } }] : []),
        '-',
        { label: unread.length ? tt(`全部标为已读 (${unread.length})`, `Mark All as Read (${unread.length})`) : tt('全部标为已读', 'Mark All as Read'), icon: 'check', disabled: !unread.length, run: () => markAllRead(app, unread) },
    ], { align: 'end', label: tt('筛选与排序', 'Filter & Sort') })
}

// That something waits for the person's consent there, unless it is on the screen.
const askMark = (app, chat) => (chat !== activeChatOf(app) && consent.waiting(app.identity.id, chat === 'main' ? null : chat).length
    ? `<span class="chat-meta"><span class="dot ask" role="img" aria-label="${tt('等你审批', 'Needs approval')}" title="${tt('等你审批', 'Needs approval')}"></span></span>` : '')

function rowHtml(app, c, busy) {
    const shown = c.chat === activeChatOf(app)
    const name = title(c), menuButton = c.kind !== 'place' || partnerOf(app, c) ? ic('more', tt(`${name} 菜单`, `${name} menu`), { act: 'chat-menu', cls: 'more', attrs: `data-arg="${esc(c.chat)}"` }) : ''
    const kind = c.kind === 'branch' ? ' branch' : ''
    const partner = partnerOf(app, c), face = partner ? `<span class="chat-face">${renderAvatarHtml(partner, { size: 18 })}</span>` : ''
    const isBusy = !!(c.busy || busy.has(c.chat))
    const isUnread = !!(c.unread && !shown)
    const rightMeta = (c.kind === 'main' && askMark(app, 'main')) || (isBusy
        ? `<span class="chat-meta is-busy" aria-label="${word('step', 'working')}">⠿</span>`
        : isUnread
            ? `<span class="chat-meta"><span class="dot" role="img" aria-label="${tt('未读', 'Unread')}"></span></span>`
            : `<span class="chat-meta">${esc(when(c.updated, { age: true, brief: true }))}</span>`)
    const matchLine = q && c.match && c.match !== name ? `<small class="chat-match">${esc(c.match)}</small>` : ''
    return `<div class="pg-row${shown ? ' on' : ''}${kind}" data-chat="${esc(c.chat)}">`
        + `<button type="button" class="pg-chat${shown ? ' on' : ''}${isUnread ? ' unread' : ''}${isBusy ? ' busy' : ''}${matchLine ? ' has-match' : ''}" data-act="chat-open" data-arg="${esc(c.chat)}" title="${esc(name)}"${shown ? ' aria-current="page"' : ''}>`
        + `<span class="chat-line">${face}<span class="chat-name">${esc(name)}</span>${rightMeta}</span>${matchLine}</button>${menuButton}</div>`
}

// Another order of the workspaces is one that was chosen by hand.
function keepOrder(app, order) {
    if (viewPrefs().sortWorkspaces !== 'custom') setViewPref({ sortWorkspaces: 'custom' })
    app.orderWorkspaces(order)
}
// The order that a move changes: all of them, or as they are drawn when that is by name.
const orderNow = (app) => (viewPrefs().sortWorkspaces === 'custom' ? app.workspaces.map((w) => w.workspace) : shownWorkspaces)

function moveWorkspace(app, path, delta, { refocus = false } = {}) {
    const next = moveBy(orderNow(app), shownWorkspaces, path, delta)
    if (!next) return
    keepOrder(app, next)
    if (refocus) $$('.pg-ws', $('.pg-list')).find((el) => el.dataset.workspace === path)?.querySelector('.ws-tog').focus()
}

function mountWorkspaceDrag(list, app) {
    // Capture-phase click suppressor so releasing a drag never opens a workspace.
    list.addEventListener('click', (e) => {
        if (!suppressNextClick) return
        suppressNextClick = false
        e.preventDefault()
        e.stopPropagation()
    }, true)

    list.addEventListener('pointerdown', (e) => {
        if (e.button !== 0 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return
        if (e.target.closest('.ws-acts')) return
        const head = e.target.closest('.ws-head')
        if (!head) return
        const sourceEl = head.closest('.pg-ws')
        if (!sourceEl || q || $$('.pg-ws', list).length < 2) return
        const draggedId = sourceEl.dataset.workspace
        if (!draggedId) return

        const headRect = head.getBoundingClientRect()
        const state = {
            pointerId: e.pointerId,
            draggedId,
            sourceEl,
            head,
            startX: e.clientX,
            startY: e.clientY,
            offsetY: e.clientY - headRect.top,
            left: headRect.left,
            width: headRect.width,
            active: false,
            ghost: null,
            dropLine: null,
            dropTargetId: null,
            dropPos: null,
            lastClientX: e.clientX,
            lastClientY: e.clientY,
            rafScroll: 0,
        }

        const positionGhost = () => {
            if (!state.ghost) return
            const x = Math.max(8, Math.min(state.lastClientX + 14, window.innerWidth - 220))
            const y = Math.max(8, Math.min(state.lastClientY + 14, window.innerHeight - 36))
            state.ghost.style.left = `${Math.round(x)}px`
            state.ghost.style.top = `${Math.round(y)}px`
        }

        const updateDropTarget = (clientY) => {
            const items = $$('.pg-ws', list)
            if (items.length < 2) return
            let targetEl = null
            let pos = 'before'
            for (let i = 0; i < items.length; i++) {
                const r = items[i].getBoundingClientRect()
                const mid = r.top + r.height / 2
                if (clientY < mid) {
                    targetEl = items[i]
                    pos = 'before'
                    break
                }
            }
            if (!targetEl) {
                targetEl = items[items.length - 1]
                pos = 'after'
            }
            const visible = items.map((el) => el.dataset.workspace)
            const targetId = targetEl.dataset.workspace
            const preview = reorder(orderNow(app), visible, draggedId, targetId, pos)
            if (!preview) {
                state.dropTargetId = null
                state.dropPos = null
                if (state.dropLine) state.dropLine.hidden = true
                return
            }
            state.dropTargetId = targetId
            state.dropPos = pos
            if (state.dropLine) {
                const listRect = list.getBoundingClientRect()
                const tr = targetEl.getBoundingClientRect()
                const y = (pos === 'before' ? tr.top : tr.bottom) - listRect.top + list.scrollTop
                state.dropLine.style.top = `${Math.max(0, Math.round(y))}px`
                state.dropLine.hidden = false
            }
        }

        const stepAutoScroll = () => {
            if (!state.active) { state.rafScroll = 0; return }
            const lr = list.getBoundingClientRect()
            const edge = 32
            let delta = 0
            if (state.lastClientY < lr.top + edge) delta = -Math.max(2, Math.round((lr.top + edge - state.lastClientY) / 3))
            else if (state.lastClientY > lr.bottom - edge) delta = Math.max(2, Math.round((state.lastClientY - (lr.bottom - edge)) / 3))
            if (delta !== 0) {
                list.scrollTop += delta
                updateDropTarget(state.lastClientY)
                state.rafScroll = requestAnimationFrame(stepAutoScroll)
            } else {
                state.rafScroll = 0
            }
        }

        const startDrag = () => {
            state.active = true
            activeDrag = state
            sourceEl.classList.add('is-dragging')
            document.body.classList.add('ws-dragging')
            const ghost = document.createElement('div')
            ghost.className = 'ws-ghost'
            const tog = head.querySelector('.ws-tog')
            const labelEl = tog && tog.querySelector('span')
            const isSsh = isRemote(app.workspace(draggedId))
            ghost.innerHTML = `${icon(isSsh ? 'server' : 'folder', 13)}<span>${esc(labelEl ? labelEl.textContent : draggedId)}</span>`
            ;(overlayHost() || document.body).appendChild(ghost)
            state.ghost = ghost
            positionGhost()

            const dropLine = document.createElement('div')
            dropLine.className = 'ws-drop-line'
            dropLine.hidden = true
            list.appendChild(dropLine)
            state.dropLine = dropLine
            updateDropTarget(state.lastClientY)
        }

        const cleanup = (commit) => {
            if (state.rafScroll) cancelAnimationFrame(state.rafScroll)
            window.removeEventListener('pointermove', onMove)
            window.removeEventListener('pointerup', onUp)
            window.removeEventListener('pointercancel', onCancel)
            window.removeEventListener('keydown', onKey, true)
            window.removeEventListener('blur', onCancel)
            const wasActive = state.active
            const targetId = state.dropTargetId
            const pos = state.dropPos
            state.active = false
            if (activeDrag === state) activeDrag = null
            sourceEl.classList.remove('is-dragging')
            document.body.classList.remove('ws-dragging')
            if (state.ghost) state.ghost.remove()
            if (state.dropLine) state.dropLine.remove()
            if (wasActive) {
                suppressNextClick = true
                setTimeout(() => { suppressNextClick = false }, 0)
            }
            const items = $$('.pg-ws', list)
            const visible = items.map((el) => el.dataset.workspace)
            const nextOrder = (commit && wasActive && targetId && pos)
                ? reorder(orderNow(app), visible, draggedId, targetId, pos)
                : null
            if (nextOrder) {
                deferredDrawApp = null
                keepOrder(app, nextOrder)
            } else if (deferredDrawApp) {
                const pending = deferredDrawApp
                deferredDrawApp = null
                draw(pending)
            }
        }

        const onMove = (ev) => {
            if (ev.pointerId !== state.pointerId) return
            state.lastClientX = ev.clientX
            state.lastClientY = ev.clientY
            if (!state.active) {
                if (Math.hypot(ev.clientX - state.startX, ev.clientY - state.startY) < DRAG_THRESHOLD) return
                startDrag()
            }
            ev.preventDefault()
            positionGhost()
            updateDropTarget(ev.clientY)
            if (!state.rafScroll) {
                const lr = list.getBoundingClientRect()
                if (ev.clientY < lr.top + 32 || ev.clientY > lr.bottom - 32) {
                    state.rafScroll = requestAnimationFrame(stepAutoScroll)
                }
            }
        }
        const onUp = (ev) => {
            if (ev.pointerId !== state.pointerId) return
            cleanup(true)
        }
        const onCancel = () => cleanup(false)
        const onKey = (ev) => {
            if (ev.key === 'Escape' && state.active) {
                ev.preventDefault()
                ev.stopPropagation()
                cleanup(false)
            }
        }

        window.addEventListener('pointermove', onMove)
        window.addEventListener('pointerup', onUp)
        window.addEventListener('pointercancel', onCancel)
        window.addEventListener('keydown', onKey, true)
        window.addEventListener('blur', onCancel)
    })
}

// What the person makes of a branch in the lists: the items of its menu. `done` is called once it is so.
export function branchItems(identity, c, done) {
    const change = async (going) => { const r = await going; if (r.ok) done(r.data.chats); else said(r) }
    return [
        { label: tt('重命名', 'Rename'), icon: 'edit', key: 'f2', run: async () => {
            const name = await ask({ title: tt('重命名', 'Rename'), label: tt('名字', 'Name'), value: title(c) })
            if (name !== null && name !== title(c)) change(agent.rename(identity, c.chat, name))
        } },
        { label: tt('不显示', 'Hide'), icon: 'close', run: async () => {
            if (c.unread) await agent.opened(identity, c.chat)
            change(agent.hide(identity, c.chat))
        } },
    ]
}
// The items of the menu of a row: what can be done with the conversation, and with the partner it is with.
function chatItems(app, chat) {
    const c = app.chats.find((one) => one.chat === chat)
    if (!c) return null
    const read = c.unread && c.chat !== activeChatOf(app) ? [{ label: tt('标为已读', 'Mark read'), icon: 'check', run: () => markAllRead(app, [c]) }] : []
    if (c.kind === 'branch') return [...read, ...branchItems(app.identity.id, c, (chats) => { app.chats = chats; draw(app); if (q) app.refreshList() })]
    const partner = c.kind === 'main' ? app.identity : partnerOf(app, c)
    return [...read, ...(partner ? app.partnerItems(partner.id) : [])]
}

function workspaceItems(app, path) {
    const w = app.workspace(path)
    if (!w) return null
    const { folder, ssh } = w.place, at = shownWorkspaces.indexOf(path)
    const where = ssh ? `${ssh.target}:${ssh.folder}` : folder
    return [
        { label: tt('复制路径', 'Copy path'), icon: 'copy', run: () => copy(where, tt('路径已复制', 'Path copied')) },
        ...(ssh ? [{ label: tt('打开此主机的其他目录…', 'Open folder on this host…'), icon: 'folderPlus',
            run: () => app.openWorkspaceSsh({ host: ssh.target, port: ssh.port, path: ssh.folder }) }] : []),
        ...(shownWorkspaces.length > 1 ? [
            '-',
            { label: tt('上移', 'Move up'), icon: 'up', keys: 'Alt+↑', disabled: at === 0, run: () => moveWorkspace(app, path, -1) },
            { label: tt('下移', 'Move down'), icon: 'down', keys: 'Alt+↓', disabled: at === shownWorkspaces.length - 1, run: () => moveWorkspace(app, path, 1) },
        ] : []),
        '-',
        w.state === 'connected' ? { label: tt('断开', 'Disconnect'), icon: 'close', run: () => app.disconnectWorkspace(w) }
            : { label: tt('连接', 'Connect'), icon: 'retry', run: () => app.reconnectWorkspace(w) },
    ]
}

function workspaceHtml(app, w, draggable) {
    const shown = w.workspace === activeChatOf(app), off = stateText(w)
    const meta = askMark(app, w.workspace) || (w.running ? `<span class="chat-meta is-busy" aria-label="${word('step', 'working')}">⠿</span>` : off ? `<span class="chat-meta">${esc(off)}</span>` : '')
    return `<div class="pg-ws${draggable ? ' can-drag' : ''}${off ? ' off' : ''}" data-workspace="${esc(w.workspace)}">`
        + `<div class="ws-head${shown ? ' on' : ''}" title="${esc(`${w.title}\n${whereOf(w)}`)}">`
        + `<button type="button" class="ws-tog" data-act="chat-open" data-arg="${esc(w.workspace)}"${shown ? ' aria-current="page"' : ''}>${icon(isRemote(w) ? 'server' : 'folder', 13)}<span>${esc(w.title)}</span>${meta}</button>`
        + `<span class="ws-acts">${ic('more', tt(`${w.title} 菜单`, `${w.title} menu`), { act: 'workspace-menu', cls: 'pa', attrs: `data-arg="${esc(w.workspace)}"` })}</span></div></div>`
}

export function draw(app) {
    const list = $('.pg-list'); if (!list) return
    const busy = new Set(app.life.busy || [])
    let html
    if (q) {
        html = `<div class="pg-sec"><span>${tt('搜索结果', 'Search results')}</span></div>`
            + (found === null ? loading(tt('搜索中…', 'Searching…'))
                : found.length ? found.map((c) => rowHtml(app, c, busy)).join('')
                    : empty(tt('没有找到', 'Nothing found'), ''))
    } else if (!app.chats.length) {
        const why = failed.get('/api/agent/chats')
        html = why ? problem(why, { title: tt('无法加载对话列表', 'Could not load conversations'), retry: 'chats-retry' }) : loading()
    } else {
        const v = viewPrefs(), activeChat = activeChatOf(app)
        const matches = (c) => (v.filter === 'unread' ? !!(c.unread && c.chat !== activeChat)
            : v.filter === 'busy' ? !!(c.busy || busy.has(c.chat)) : true)
        const byChoice = (a, b) => (v.sortChats === 'title' ? title(a).localeCompare(title(b))
            : v.sortChats === 'created' ? (b.created || 0) - (a.created || 0) : (b.updated || 0) - (a.updated || 0))
        const workspaces = [...app.workspaces]
        if (v.sortWorkspaces === 'name') workspaces.sort((a, b) => a.title.localeCompare(b.title))
        shownWorkspaces = workspaces.map((w) => w.workspace)
        const others = app.chats.filter((c) => c.kind !== 'main' && c.kind !== 'branch')
        const branches = app.chats.filter((c) => c.kind === 'branch' && (!c.hidden || c.chat === activeChat) && matches(c)).sort(byChoice)
        const shown = others.filter(matches).sort(byChoice)
        const bits = [
            { unread: tt('仅未读', 'Unread'), busy: word('step', 'working') }[v.filter],
            { created: tt('按创建', 'Created'), title: tt('按名称', 'A–Z') }[v.sortChats],
        ].filter(Boolean)
        html = app.chats.filter((c) => c.kind === 'main').map((c) => rowHtml(app, c, busy)).join('')
            + branches.map((c) => rowHtml(app, c, busy)).join('')
            + `<div class="pg-sec"><span>${tt('工作区', 'Workspaces')}</span>`
            + `<span class="sec-acts">${ic('filter', tt('筛选与排序', 'Filter & Sort'), { act: 'chats-filter', cls: hasCustomView() ? 'filter-btn on' : 'filter-btn' })}${ic('server', tt('连接 SSH', 'Connect SSH'), { act: 'workspace-open-ssh' })}${ic('folderPlus', tt('打开文件夹', 'Open folder'), { act: 'workspace-open-folder' })}</span></div>`
            + (bits.length ? `<div class="pg-filter-bar"><span>${esc(bits.join(' · '))}</span><button type="button" data-act="chats-filter-reset">${tt('重置', 'Reset')}</button></div>` : '')
            + (workspaces.length ? workspaces.map((w) => workspaceHtml(app, w, workspaces.length > 1)).join('')
                : `<button type="button" class="ws-empty" data-act="workspace-open-folder">${icon('folderPlus', 13)}<span>${tt('打开文件夹…', 'Open folder…')}</span></button>`
                + `<button type="button" class="ws-empty" data-act="workspace-open-ssh">${icon('server', 13)}<span>${tt('连接 SSH…', 'Connect SSH…')}</span></button>`)
            + (others.length ? `<div class="pg-sec"><span>${tt('和别人的对话', 'With others')}</span></div>`
                + (shown.length ? shown.map((c) => rowHtml(app, c, busy)).join('') : empty(tt('没有找到', 'Nothing found'), '')) : '')
    }
    if (activeDrag && activeDrag.active) {
        deferredDrawApp = app
    } else if (list._html !== html) {
        // drawn again only when something changed, and the keyboard stays on the row/control it was on
        const at = document.activeElement && list.contains(document.activeElement) ? document.activeElement : null
        const row = at && at.closest('.pg-row, .pg-ws'), key = row && (row.dataset.chat || row.dataset.workspace)
        list._html = html; list.innerHTML = html
        const same = row && $$('.pg-row, .pg-ws', list).find((r) => (r.dataset.chat || r.dataset.workspace) === key)
        if (same) same.querySelector('.pg-chat, .ws-tog').focus()
    }
    const backBtn = $('.pg-top .nav-back'), fwdBtn = $('.pg-top .nav-fwd')
    if (backBtn) backBtn.disabled = !(app.canNavBack && app.canNavBack())
    if (fwdBtn) fwdBtn.disabled = !(app.canNavForward && app.canNavForward())
    syncSearchButton()
}

function syncSearchButton() {
    const btn = $('.pg-ic.search-btn')
    if (!btn) return
    const f = $('.pg-find')
    const open = !!(f && f.classList.contains('on'))
    btn.classList.toggle('on', open)
    btn.setAttribute('aria-pressed', open ? 'true' : 'false')
}

// Ctrl+Shift+F: open and focus the search field.
export function search(app) {
    if (app.showSide) app.showSide()
    const f = $('.pg-find')
    if (!f) return
    f.classList.add('on')
    syncSearchButton()
    if (typeof f.focus === 'function') f.focus()
    if (typeof f.select === 'function') f.select()
}

export function closeSearch(app, { focusChat = false } = {}) {
    const f = $('.pg-find')
    if (!f || !f.classList.contains('on')) return false
    clearTimeout(searching)
    const hadQuery = !!q || !!f.value
    f.value = ''
    q = ''
    f.classList.remove('on')
    found = null
    syncSearchButton()
    if (hadQuery) {
        draw(app)
        if (app.refreshList) app.refreshList()
    }
    if (focusChat) {
        const current = $('.pg-chat.on') || $('.pg-chat')
        if (current && typeof current.focus === 'function') current.focus()
    }
    return true
}

export function toggleSearch(app) {
    const f = $('.pg-find')
    if (f && f.classList.contains('on')) {
        closeSearch(app)
        return false
    }
    search(app)
    return true
}

// Esc in the search field: back to the list.
export function escape(app) {
    const f = $('.pg-find')
    if (f && (document.activeElement === f || f.classList.contains('on'))) {
        return closeSearch(app, { focusChat: document.activeElement === f })
    }
    return false
}
