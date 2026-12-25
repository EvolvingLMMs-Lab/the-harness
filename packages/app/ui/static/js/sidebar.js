// The left column of the workspace: the conversation with the agent, the connected project folders, and the
// conversations and groups on connected platforms, which are read here. After Hermes Desktop's session
// list ("Sessions & profiles", the left sidebar): the search looks in titles and in what was said (the host does it).
import { esc, tt, when } from './i18n.js'
import { agent, failed } from './api.js'
import { $, $$, ic, on, menu, overlayHost, said, toast, loading, empty, problem, copy } from './ui.js'
import { icon } from './icons.js'
import { prefs } from './prefs.js'
import * as keys from './keys.js'

// Milliseconds after the last key before the host is asked to search.
const SEARCH_MS = 200
const DRAG_THRESHOLD = 5
const PROJECT_KINDS = new Set(['folder', 'ssh'])

let q = '' // what the search field holds
let found = null // the host's answer for the search; null while it is read
let searching = null
let activeDrag = null // pointer-based project drag session
let deferredDrawApp = null // redraw deferred until drag finishes
let suppressNextClick = false
let lastVisibleProjectIds = [] // current rendered visual order of projects in .pg-list

const DEFAULT_VIEW = { sortChats: 'updated', sortProjects: 'custom', filter: 'all' }
const viewPrefs = () => ({ ...DEFAULT_VIEW, ...(prefs.get('side.view', {}) || {}) })
function setViewPref(patch) {
    prefs.set('side.view', { ...viewPrefs(), ...patch })
}
const hasCustomView = () => { const v = viewPrefs(); return Object.keys(DEFAULT_VIEW).some((key) => v[key] !== DEFAULT_VIEW[key]) }

// Reorder `draggedId` relative to `targetId` ('before' | 'after') within `visibleIds`,
// then merge back into `allProjectIds` so filtered/hidden projects keep their original slots.
// Returns null when the move is a no-op or invalid.
export function reorderProjectIds(allProjectIds, visibleIds, draggedId, targetId, position = 'before') {
    const all = Array.isArray(allProjectIds) ? [...allProjectIds] : []
    const visible = Array.isArray(visibleIds) ? [...visibleIds] : []
    if (!draggedId || !targetId || draggedId === targetId) return null
    const fromIdx = visible.indexOf(draggedId)
    const toIdx = visible.indexOf(targetId)
    if (fromIdx < 0 || toIdx < 0) return null
    const nextVisible = [...visible]
    nextVisible.splice(fromIdx, 1)
    let insertAt = nextVisible.indexOf(targetId)
    if (position === 'after') insertAt += 1
    nextVisible.splice(insertAt, 0, draggedId)
    if (nextVisible.every((id, i) => id === visible[i])) return null
    const visibleSet = new Set(visible)
    let cursor = 0
    const merged = all.map((id) => (visibleSet.has(id) ? nextVisible[cursor++] : id))
    for (const id of nextVisible.slice(cursor)) {
        if (!merged.includes(id)) merged.push(id)
    }
    return merged
}

export function moveProjectByDelta(allProjectIds, visibleIds, projectId, delta) {
    const visible = Array.isArray(visibleIds) ? visibleIds : []
    const idx = visible.indexOf(projectId)
    if (idx < 0 || !delta) return null
    const targetIdx = idx + delta
    if (targetIdx < 0 || targetIdx >= visible.length) return null
    return reorderProjectIds(allProjectIds, visible, projectId, visible[targetIdx], delta < 0 ? 'before' : 'after')
}

export function applyPlacesOrder(allPlaces, orderedProjectIds) {
    const places = Array.isArray(allPlaces) ? allPlaces : []
    const order = Array.isArray(orderedProjectIds) ? orderedProjectIds : []
    const projectRows = places.filter((p) => p && PROJECT_KINDS.has(p.kind))
    const byId = new Map(projectRows.map((p) => [p.id, p]))
    const ordered = []
    const seen = new Set()
    for (const pid of order) {
        if (byId.has(pid) && !seen.has(pid)) {
            seen.add(pid)
            ordered.push(byId.get(pid))
        }
    }
    for (const p of projectRows) {
        if (!seen.has(p.id)) ordered.push(p)
    }
    let idx = 0
    return places.map((p) => (p && PROJECT_KINDS.has(p.kind) ? ordered[idx++] : p))
}

export const title = (c) => (c.kind === 'main' ? tt('主对话', 'Main') : c.title || c.chat)
export const projectName = (p) => String(p.title || p.id || '').replace(/^(folder|ssh)\s*·\s*/i, '').trim()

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
  <nav class="pg-list" aria-label="${tt('项目与对话', 'Projects and conversations')}">${loading()}</nav>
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
    // the keyboard in the list: arrows move between conversations, Alt+arrows move a project
    list.addEventListener('keydown', (e) => {
        const projHead = e.target.closest('.pg-proj-head')
        if (projHead && e.altKey && !e.ctrlKey && !e.metaKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
            const proj = projHead.closest('.pg-proj')
            const pid = proj && proj.dataset.project
            if (pid) {
                e.preventDefault()
                reorderProjectStep(app, pid, e.key === 'ArrowUp' ? -1 : 1, { refocus: true })
                return
            }
        }
        const row = e.target.closest('.pg-row')
        if (!row || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return
        const rows = $$('.pg-row', list)
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            const next = rows[rows.indexOf(row) + (e.key === 'ArrowDown' ? 1 : -1)]
            if (next) next.querySelector('.pg-chat').focus()
        }
    })
    mountProjectDrag(list, app)
    list.addEventListener('contextmenu', (e) => {
        const projHead = e.target.closest('.pg-proj-head')
        const proj = projHead && projHead.closest('.pg-proj')
        if (!proj || !proj.dataset.project) return
        e.preventDefault()
        projectMenu(app, proj.dataset.project, projHead.querySelector('[data-act="project-menu"]'), { x: e.clientX, y: e.clientY })
    })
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
    on('project-pick', (n) => app.pickProject(n.dataset.arg))
    on('project-menu', (n) => projectMenu(app, n.dataset.arg, n))
}

const activeChatOf = (app) => (app.view === 'chat' && !app.section ? app.chat : null)

async function markAllRead(app, items) {
    for (const c of items) c.unread = 0
    draw(app)
    await Promise.all(items.map((c) => agent.opened(app.identity.id, c.chat)))
    await app.refreshList()
    toast(tt('已全部标为已读', 'Marked all as read'))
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
        { head: tt('项目排序', 'Sort Projects') },
        { label: tt('默认顺序', 'Custom Order'), checked: v.sortProjects === 'custom', run: pick({ sortProjects: 'custom' }) },
        { label: tt('名称排序', 'Name'), checked: v.sortProjects === 'name', run: pick({ sortProjects: 'name' }) },
        { head: tt('筛选', 'Filter') },
        { label: tt('全部对话', 'All'), checked: v.filter === 'all', run: pick({ filter: 'all' }) },
        { label: tt('仅未读', 'Unread'), checked: v.filter === 'unread', run: pick({ filter: 'unread' }) },
        { label: tt('进行中', 'Running'), checked: v.filter === 'busy', run: pick({ filter: 'busy' }) },
        ...(hasCustomView() ? ['-', { label: tt('重置筛选与排序', 'Reset filters'), icon: 'retry', run: () => { prefs.set('side.view', { ...DEFAULT_VIEW }); draw(app) } }] : []),
        '-',
        { label: unread.length ? tt(`全部标为已读 (${unread.length})`, `Mark All as Read (${unread.length})`) : tt('全部标为已读', 'Mark All as Read'), icon: 'check', disabled: !unread.length, run: () => markAllRead(app, unread) },
    ], { align: 'end', label: tt('筛选与排序', 'Filter & Sort') })
}

function rowHtml(app, c, busy, extraCls = '') {
    const shown = c.chat === activeChatOf(app)
    const name = title(c)
    const isBusy = !!(c.busy || busy.has(c.chat))
    const isUnread = !!(c.unread && !shown)
    const rightMeta = isBusy
        ? `<span class="chat-meta is-busy" aria-label="${tt('运行中', 'Running')}">⠿</span>`
        : isUnread
            ? `<span class="chat-meta"><span class="dot" role="img" aria-label="${tt('未读', 'Unread')}"></span></span>`
            : `<span class="chat-meta">${esc(when(c.updated, { age: true, brief: true }))}</span>`
    const matchLine = q && c.match && c.match !== name ? `<small class="chat-match">${esc(c.match)}</small>` : ''
    return `<div class="pg-row${shown ? ' on' : ''}${extraCls ? ' ' + extraCls : ''}" data-chat="${esc(c.chat)}">`
        + `<button type="button" class="pg-chat${shown ? ' on' : ''}${isUnread ? ' unread' : ''}${isBusy ? ' busy' : ''}${matchLine ? ' has-match' : ''}" data-act="chat-open" data-arg="${esc(c.chat)}" title="${esc(name)}"${shown ? ' aria-current="page"' : ''}>`
        + `<span class="chat-line"><span class="chat-name">${esc(name)}</span>${rightMeta}</span>${matchLine}</button></div>`
}

async function commitProjectReorder(app, nextOrder, { refocusId = null } = {}) {
    if (!nextOrder || !nextOrder.length) return false
    const v = viewPrefs()
    if (v.sortProjects !== 'custom') setViewPref({ sortProjects: 'custom' })
    if (app.life && Array.isArray(app.life.places)) {
        app.life.places = applyPlacesOrder(app.life.places, nextOrder)
    }
    draw(app)
    if (refocusId) {
        const list = $('.pg-list')
        const btn = list && list.querySelector(`.pg-proj[data-project="${refocusId}"] .proj-tog`)
        if (btn && typeof btn.focus === 'function') btn.focus()
    }
    const r = await agent.places(app.identity.id, { action: 'reorder', order: nextOrder })
    if (!r.ok) {
        said(r)
        await app.refreshList()
        return false
    }
    if (r.data && Array.isArray(r.data.places) && app.life) {
        app.life.places = r.data.places
        draw(app)
    }
    return true
}

function currentAllProjectIds(app) {
    const raw = (app.life && app.life.places) || []
    return raw.filter((p) => p && PROJECT_KINDS.has(p.kind)).map((p) => p.id)
}

function reorderProjectStep(app, placeId, delta, { refocus = false } = {}) {
    const visible = lastVisibleProjectIds.length ? lastVisibleProjectIds : currentAllProjectIds(app)
    const allIds = viewPrefs().sortProjects === 'custom' ? currentAllProjectIds(app) : visible
    const nextOrder = moveProjectByDelta(allIds, visible, placeId, delta)
    if (!nextOrder) return
    commitProjectReorder(app, nextOrder, { refocusId: refocus ? placeId : null })
}

function canReorderProjects(list) {
    if (q) return false
    return $$('.pg-proj[data-project]', list).length > 1
}

function mountProjectDrag(list, app) {
    // Capture-phase click suppressor so releasing a drag never picks a project.
    list.addEventListener('click', (e) => {
        if (!suppressNextClick) return
        suppressNextClick = false
        e.preventDefault()
        e.stopPropagation()
    }, true)

    list.addEventListener('pointerdown', (e) => {
        if (e.button !== 0 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return
        if (e.target.closest('.proj-acts')) return
        const head = e.target.closest('.pg-proj-head')
        if (!head) return
        const sourceEl = head.closest('.pg-proj[data-project]')
        if (!sourceEl || !canReorderProjects(list)) return
        const draggedId = sourceEl.dataset.project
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
            const items = $$('.pg-proj[data-project]', list)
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
            const visible = items.map((el) => el.dataset.project)
            const targetId = targetEl.dataset.project
            const allIds = viewPrefs().sortProjects === 'custom' ? currentAllProjectIds(app) : visible
            const preview = reorderProjectIds(allIds, visible, draggedId, targetId, pos)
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
            document.body.classList.add('proj-dragging')
            const ghost = document.createElement('div')
            ghost.className = 'pg-proj-ghost'
            const tog = head.querySelector('.proj-tog')
            const labelEl = tog && tog.querySelector('span')
            const isSsh = !!(app.life && (app.life.places || []).find((p) => p.id === draggedId && p.kind === 'ssh'))
            ghost.innerHTML = `${icon(isSsh ? 'server' : 'folder', 13)}<span>${esc(labelEl ? labelEl.textContent : draggedId)}</span>`
            ;(overlayHost() || document.body).appendChild(ghost)
            state.ghost = ghost
            positionGhost()

            const dropLine = document.createElement('div')
            dropLine.className = 'pg-proj-drop-line'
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
            document.body.classList.remove('proj-dragging')
            if (state.ghost) state.ghost.remove()
            if (state.dropLine) state.dropLine.remove()
            if (wasActive) {
                suppressNextClick = true
                setTimeout(() => { suppressNextClick = false }, 0)
            }
            const items = $$('.pg-proj[data-project]', list)
            const visible = items.map((el) => el.dataset.project)
            const allIds = viewPrefs().sortProjects === 'custom' ? currentAllProjectIds(app) : visible
            const nextOrder = (commit && wasActive && targetId && pos)
                ? reorderProjectIds(allIds, visible, draggedId, targetId, pos)
                : null
            if (nextOrder) {
                deferredDrawApp = null
                commitProjectReorder(app, nextOrder)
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

function projectMenu(app, placeId, anchor, point) {
    const p = (app.life.places || []).find((x) => x.id === placeId)
    if (!p) return
    const pathText = p.kind === 'ssh' ? `${p.target || p.host || ''}:${p.folder || '~'}` : (p.folder || '')
    const visible = lastVisibleProjectIds.length ? lastVisibleProjectIds : currentAllProjectIds(app)
    const idx = visible.indexOf(placeId)
    const canMove = !q && visible.length > 1 && idx >= 0
    menu(anchor, [
        ...(pathText ? [{ label: tt('复制路径', 'Copy path'), icon: 'copy', run: () => copy(pathText, tt('路径已复制', 'Path copied')) }] : []),
        ...(p.kind === 'ssh' ? [{ label: tt('在此主机打开其他目录…', 'Open folder on this host…'), icon: 'folderPlus', run: () => app.openSshFolder && app.openSshFolder(p) }] : []),
        ...(canMove ? [
            '-',
            { label: tt('上移', 'Move up'), icon: 'up', keys: 'Alt+↑', disabled: idx === 0, run: () => reorderProjectStep(app, placeId, -1) },
            { label: tt('下移', 'Move down'), icon: 'down', keys: 'Alt+↓', disabled: idx === visible.length - 1, run: () => reorderProjectStep(app, placeId, 1) },
        ] : []),
        '-',
        { label: tt('从项目列表移除', 'Remove project'), icon: 'trash', danger: true, run: async () => {
            const r = await agent.places(app.identity.id, { action: 'disconnect', place: placeId })
            if (!r.ok) return said(r)
            await app.refreshList()
        } },
    ], { label: p.title || placeId, point })
}

function projectHtml(app, p, draggable) {
    const label = projectName(p), picked = app.pickedPlace() === p.id
    const path = p.kind === 'ssh' ? `SSH · ${p.target || p.host}:${p.folder || '~'}` : (p.folder || '')
    return `<div class="pg-proj${draggable ? ' can-drag' : ''}" data-project="${esc(p.id)}">`
        + `<div class="pg-proj-head${picked ? ' on' : ''}" title="${esc(path)}">`
        + `<button type="button" class="proj-tog" data-act="project-pick" data-arg="${esc(p.id)}" aria-pressed="${picked}">${icon(p.kind === 'ssh' ? 'server' : 'folder', 13)}<span>${esc(label)}</span></button>`
        + `<span class="proj-acts">${ic('more', tt(`${label} 菜单`, `${label} menu`), { act: 'project-menu', cls: 'pa', attrs: `data-arg="${esc(p.id)}"` })}</span></div></div>`
}

export function draw(app) {
    const list = $('.pg-list'); if (!list) return
    const busy = new Set(app.life.busy || [])
    let html
    if (q) {
        html = `<div class="pg-sec"><span>${tt('搜索结果', 'Search results')}</span></div>`
            + (found === null ? loading(tt('搜索中…', 'Searching…'))
                : found.length ? found.map((c) => rowHtml(app, c, busy)).join('')
                    : empty(tt(`没有对话匹配“${q}”`, `No matches for "${q}"`), ''))
    } else if (!app.chats.length) {
        const why = failed.get('/api/agent/chats')
        html = why ? problem(why, { title: tt('无法加载对话列表', 'Could not load conversations'), retry: 'chats-retry' }) : loading()
    } else {
        const v = viewPrefs(), activeChat = activeChatOf(app)
        const matches = (c) => (v.filter === 'unread' ? !!(c.unread && c.chat !== activeChat)
            : v.filter === 'busy' ? !!(c.busy || busy.has(c.chat)) : true)
        const byChoice = (a, b) => (v.sortChats === 'title' ? title(a).localeCompare(title(b))
            : v.sortChats === 'created' ? (b.created || 0) - (a.created || 0) : (b.updated || 0) - (a.updated || 0))
        const projects = (app.life.places || []).filter((p) => PROJECT_KINDS.has(p.kind))
        if (v.sortProjects === 'name') projects.sort((a, b) => projectName(a).localeCompare(projectName(b)))
        lastVisibleProjectIds = projects.map((p) => p.id)
        const others = app.chats.filter((c) => c.kind !== 'main')
        const shown = others.filter(matches).sort(byChoice)
        const bits = [
            { unread: tt('仅未读', 'Unread'), busy: tt('进行中', 'Running') }[v.filter],
            { created: tt('按创建', 'Created'), title: tt('按名称', 'A–Z') }[v.sortChats],
        ].filter(Boolean)
        html = app.chats.filter((c) => c.kind === 'main').map((c) => rowHtml(app, c, busy, 'main-row')).join('')
            + `<div class="pg-sec"><span>${tt('项目', 'Projects')}</span>`
            + `<span class="sec-acts">${ic('filter', tt('筛选与排序', 'Filter & Sort'), { act: 'chats-filter', cls: hasCustomView() ? 'filter-btn on' : 'filter-btn' })}${ic('server', tt('连接 SSH 远程项目', 'Connect SSH project'), { act: 'project-open-ssh' })}${ic('folderPlus', tt('打开本地文件夹', 'Open local folder'), { act: 'project-open-folder' })}</span></div>`
            + (bits.length ? `<div class="pg-filter-bar"><span>${esc(bits.join(' · '))}</span><button type="button" data-act="chats-filter-reset">${tt('重置', 'Reset')}</button></div>` : '')
            + (projects.length ? projects.map((p) => projectHtml(app, p, projects.length > 1)).join('')
                : `<button type="button" class="pg-proj-empty" data-act="project-open-folder">${icon('folderPlus', 13)}<span>${tt('打开文件夹…', 'Open folder…')}</span></button>`
                + `<button type="button" class="pg-proj-empty" data-act="project-open-ssh">${icon('server', 13)}<span>${tt('连接 SSH 项目…', 'Connect SSH…')}</span></button>`)
            + (others.length ? `<div class="pg-sec"><span>${tt('对话', 'Conversations')}</span></div>`
                + (shown.length ? shown.map((c) => rowHtml(app, c, busy)).join('') : empty(tt('没有符合筛选条件的对话', 'No matching conversations'), '')) : '')
    }
    if (activeDrag && activeDrag.active) {
        deferredDrawApp = app
    } else if (list._html !== html) {
        // drawn again only when something changed, and the keyboard stays on the row/control it was on
        const at = document.activeElement && list.contains(document.activeElement) ? document.activeElement : null
        const row = at && at.closest('.pg-row')
        list._html = html; list.innerHTML = html
        const same = row && $$('.pg-row', list).find((r) => r.dataset.chat === row.dataset.chat)
        if (same) same.querySelector('.pg-chat').focus()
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
