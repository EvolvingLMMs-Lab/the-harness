import { agent, approvals as fetchApprovals, decideApproval as sendApprovalDecision, updateMe as sendUpdateMe } from './api.js'
import { tt, esc } from './i18n.js'
import { keysOf, run, isStarted as keysStarted } from './keys.js'
import { menu, menuOpen, dialogOpen, said, setNotificationMuted, dismissWithExit } from './ui.js'
import { paletteOpen } from './palette.js'
import { openOwnerProfileDialog } from './owner_profile.js'
import * as update from './update.js'
import { SHELL_PAGES } from './shell_logic.js'

const RAIL_ICONS = {
    messages: '<svg viewBox="0 0 24 24"><path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9.5L5.5 20.5v-3H5a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z"/><line x1="7.5" y1="9.5" x2="16.5" y2="9.5"/><line x1="7.5" y1="13" x2="13" y2="13"/></svg>',
    work: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4.2l2 2.2H19a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/><line x1="3" y1="10.8" x2="21" y2="10.8"/></svg>',
    calendar: '<svg viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="15.5" rx="2"/><line x1="8" y1="3" x2="8" y2="6.5"/><line x1="16" y1="3" x2="16" y2="6.5"/><line x1="3.5" y1="10" x2="20.5" y2="10"/><rect x="10.5" y="13.5" width="3" height="3" rx="0.6" fill="currentColor" stroke="none"/></svg>',
    customize: '<svg viewBox="0 0 24 24"><line x1="3.5" y1="8" x2="6.5" y2="8"/><line x1="11.5" y1="8" x2="20.5" y2="8"/><rect x="6.5" y="5.5" width="5" height="5" rx="1.4"/><line x1="3.5" y1="16" x2="12.5" y2="16"/><line x1="17.5" y1="16" x2="20.5" y2="16"/><rect x="12.5" y="13.5" width="5" height="5" rx="1.4"/></svg>',
    moments: '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2"/><rect x="7" y="6" width="10" height="6.5" rx="1"/><line x1="7" y1="15.5" x2="16.5" y2="15.5"/><line x1="7" y1="18.3" x2="12.5" y2="18.3"/></svg>',
    inbox: '<svg viewBox="0 0 24 24"><path d="M4.5 5h15l1.5 8v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5L4.5 5z"/><path d="M3 13h5l1.5 2.5h5L16 13h5"/></svg>',
    more: '<svg viewBox="0 0 24 24"><line x1="4.5" y1="7" x2="19.5" y2="7"/><line x1="4.5" y1="12" x2="19.5" y2="12"/><line x1="4.5" y1="17" x2="19.5" y2="17"/></svg>',
}

function safeAvatarUrl(raw) {
    if (typeof raw !== 'string') return ''
    const trimmed = raw.trim()
    if (!trimmed) return ''
    if (trimmed.startsWith('/') || trimmed.startsWith('http://') || trimmed.startsWith('https://') || trimmed.startsWith('data:image/')) {
        return trimmed
    }
    return ''
}

function makeIdempotencyKey(approvalId) {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
        return `apr-decide-${approvalId}-${crypto.randomUUID()}`
    }
    return `apr-decide-${approvalId}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

export function mountRail(app, body, go, openWork, deps = {}) {
    const updateMeFn = deps.updateMe || sendUpdateMe
    const approvalsFn = deps.approvals || fetchApprovals
    const decideApprovalFn = deps.decideApproval || sendApprovalDecision
    const agentApi = deps.agent || agent
    const menuFn = deps.menu || menu
    const isMenuOpen = deps.menuOpen || menuOpen
    const isPaletteOpen = deps.paletteOpen || paletteOpen
    const isDialogOpen = deps.dialogOpen || dialogOpen
    const isKeysStarted = deps.keysStarted || keysStarted
    const setNotificationMutedFn = deps.setNotificationMuted || setNotificationMuted
    const saidFn = deps.said || said
    const updateMod = deps.update || update
    const debounceMs = deps.debounceMs !== undefined ? deps.debounceMs : 80

    const rail = document.createElement('nav')
    rail.className = 'pg-rail'
    rail.setAttribute('aria-label', tt('主页', 'Main navigation'))
    const inboxLabel = tt('审批收件箱', 'Approvals')
    rail.innerHTML = `<button class="rail-me" aria-label="${tt('我的状态', 'My status')}" aria-haspopup="menu">
        <span class="rail-me-av"></span><span class="rail-me-dot"></span></button>
        <div class="rail-nav">${SHELL_PAGES.map(({id, zh, en}) =>
            `<button class="rail-page-btn rail-btn" data-rail-page="${id}" data-tip="${tt(zh,en)}" data-keys="${keysOf('page-' + id)}">
            <span class="rail-ic">${RAIL_ICONS[id]}</span><span class="rail-label">${tt(zh, en)}</span></button>`).join('')}</div>
        <div class="rail-spacer"></div><div class="rail-foot">
        <button class="rail-btn rail-inbox" aria-label="${inboxLabel}" data-tip="${inboxLabel}" aria-haspopup="dialog"><span class="rail-ic">${RAIL_ICONS.inbox}</span></button>
        <button class="rail-btn rail-more" aria-label="${tt('更多','More')}" data-tip="${tt('更多','More')}" aria-haspopup="menu"><span class="rail-ic">${RAIL_ICONS.more}</span></button></div>`
    body.prepend(rail)
    const find = s => rail.querySelector(s)
    for (const btn of rail.querySelectorAll('[data-rail-page]')) btn.onclick = () => go(btn.dataset.railPage)

    function hasPerm(perm) {
        if (!perm) return true
        if (typeof app.hasPermission === 'function') return app.hasPermission(perm)
        if (Array.isArray(app.me?.permissions)) return app.me.permissions.includes(perm)
        return false
    }

    function badge(id, count) {
        const parent = find((['inbox', 'more'].includes(id) ? '.rail-' + id : '[data-rail-page="' + id + '"]') + ' .rail-ic')
        if (!parent) return
        let mark = parent.querySelector('i')
        if (!count) return mark?.remove()
        if (!mark) { mark = document.createElement('i'); parent.append(mark) }
        const dot = id === 'moments' || id === 'more'
        mark.className = dot ? 'rail-dot' : 'rail-badge'
        mark.textContent = dot ? '' : count > 99 ? '99+' : count
    }

    const meBtn = find('.rail-me')
    const meAv = find('.rail-me-av')
    const selectableStates = () => [
        ['online', tt('在线', 'Online'), 'normal', ''],
        ['focus', tt('专注中', 'Focus'), 'silent', tt('静默提醒，保留未读', 'Silence alerts, keep unread')],
        ['away', tt('离开', 'Away'), 'normal', ''],
    ]
    const statusLabels = () => ({
        online: tt('在线', 'Online'),
        focus: tt('专注中', 'Focus'),
        away: tt('离开', 'Away'),
        resting: tt('休整中', 'Resting'),
        offline: tt('离线', 'Offline'),
    })
    function participantName() {
        const name = String(app.me?.display_name || app.ownerProfile?.owner_name || app.me?.participant_id || '').trim()
        return name || tt('我', 'Me')
    }
    function participantInitial(name) {
        return [...name][0] || [...tt('我', 'Me')][0]
    }
    function currentStatus() {
        const raw = String(app.me?.presence?.status || 'online').trim()
        return Object.prototype.hasOwnProperty.call(statusLabels(), raw) ? raw : 'online'
    }
    function drawMe() {
        const name = participantName()
        const st = currentStatus()
        const labels = statusLabels()
        const avatarUrl = safeAvatarUrl(app.me?.avatar?.url)
        if (avatarUrl) {
            meAv.innerHTML = `<img src="${esc(avatarUrl)}" alt="${esc(name)}">`
            const img = meAv.querySelector('img')
            if (img) img.onerror = () => { meAv.textContent = participantInitial(name) }
        } else {
            meAv.textContent = participantInitial(name)
        }
        meBtn.dataset.status = st
        meBtn.dataset.tip = `${name} · ${labels[st]}`
        app.focusMuted = st === 'focus' || app.me?.presence?.delivery_mode === 'silent'
        setNotificationMutedFn(app.focusMuted)
    }
    drawMe()

    async function setStatus(next) {
        if (app.me && !hasPerm('profile.self')) {
            return saidFn({ status: 403, code: 'permission_denied', error: tt('无权限修改状态', 'No permission to update status') })
        }
        const entry = selectableStates().find(s => s[0] === next)
        const delivery_mode = entry ? entry[2] : (next === 'focus' ? 'silent' : 'normal')
        const prevMe = app.me ? { ...app.me, presence: app.me.presence ? { ...app.me.presence } : undefined } : null
        app.me = {
            ...(app.me || {}),
            presence: { ...(app.me?.presence || {}), status: next, delivery_mode },
        }
        drawMe()
        const result = await updateMeFn({ presence: { status: next, delivery_mode } })
        if (!result || !result.ok) {
            app.me = prevMe
            drawMe()
            return saidFn(result)
        }
        if (result.data && typeof result.data === 'object') {
            app.me = { ...(app.me || {}), ...result.data }
            if (result.data.display_name) {
                app.ownerProfile = { ...(app.ownerProfile || {}), owner_name: result.data.display_name }
            }
        }
        drawMe()
    }

    const openProfileDialogFn = deps.openOwnerProfileDialog || openOwnerProfileDialog

    meBtn.onclick = () => {
        const name = participantName()
        const st = currentStatus()
        const labels = statusLabels()
        const head = (st === 'resting' || st === 'offline') ? `${name} · ${labels[st]}` : name
        const canEditMe = !app.me || hasPerm('profile.self')
        menuFn(meBtn, [
            { label: head, disabled: true },
            ...(canEditMe ? [{
                label: tt('编辑个人资料…', 'Edit profile…'),
                icon: 'user',
                run: () => openProfileDialogFn(app),
            }, { sep: true }] : []),
            ...selectableStates().map(([id, label, _mode, sub]) => ({
                label,
                ...(sub ? { sub } : {}),
                icon: st === id ? 'check' : '',
                run: () => setStatus(id),
            })),
        ])
    }

    function previewTheme(nextTheme) {
        if (typeof app.previewTheme === 'function') {
            app.previewTheme(nextTheme)
            return
        }
        document.documentElement.dataset.theme = nextTheme
    }

    const more = find('.rail-more')
    more.onclick = () => {
        const dark = document.documentElement.dataset.theme === 'dark'
        const command = (icon, label, id) => ({ icon, label, keys: keysOf(id), run: () => run(id) })
        const nextTheme = dark ? 'light' : 'dark'
        menuFn(more, [
            command('search', tt('全局搜索', 'Search everywhere'), 'palette'),
            command('sidebar', tt('切换左栏', 'Toggle sidebar'), 'sidebar'),
            {
                icon: 'sliders',
                label: dark ? tt('浅色模式', 'Light mode') : tt('深色模式', 'Dark mode'),
                run: async () => {
                    if (app.me && !hasPerm('settings.global.write')) {
                        previewTheme(nextTheme)
                        return
                    }
                    const r = await app.saveSetting('general', 'theme', nextTheme)
                    if (!r || !r.ok) {
                        if (r && (r.status === 403 || r.code === 'permission_denied')) {
                            previewTheme(nextTheme)
                            return
                        }
                        saidFn(r)
                    }
                },
            },
            command('keyboard', tt('快捷键', 'Keyboard shortcuts'), 'shortcuts'),
            command('settings', tt('系统设置', 'Settings'), 'settings'),
            typeof updateMod.moreMenuItem === 'function'
                ? updateMod.moreMenuItem(app)
                : (updateMod.menuItem(app) || { icon: 'retry', label: tt('检查更新', 'Check for updates'), run: () => updateMod.check(app, { notify: true }) }),
        ], { side: 'top' })
    }

    let a1Approvals = []
    const staleA1 = new Map()
    const legacyPending = new Map()
    const pendingKeys = new Map()
    const inFlight = new Set()
    const trigger = find('.rail-inbox')
    let panel = null
    let listener = null
    let previous = null
    let refreshTimer = null
    let disposed = false

    function canDecideA1(item) {
        const myId = app.me?.participant_id || ''
        if (Array.isArray(item.approvers) && item.approvers.length > 0) {
            return Boolean(myId) && item.approvers.includes(myId)
        }
        return hasPerm('approval.decide')
    }

    function canDecideLegacy() {
        return app.me ? hasPerm('approval.decide') : true
    }

    function requesterLabel(requesterId) {
        const id = String(requesterId || '').trim()
        if (!id) return tt('未知请求方', 'Unknown')
        const found = (app.identities || []).find(i => i.id === id)
        return found?.name || id
    }

    function jumpTargetForA1(item) {
        const payload = item && typeof item.request_payload === 'object' ? item.request_payload : null
        const identity = payload?.identity || payload?.partner_id || ''
        if (!identity) return null
        return { identity, chat: payload?.chat || 'main' }
    }

    function close(refocus = false, { force = false } = {}) {
        if (!panel) return false
        if (!force && (isPaletteOpen() || isDialogOpen())) return false
        const closingPanel = panel
        listener?.abort()
        listener = null
        panel = null
        staleA1.clear()
        trigger.setAttribute('aria-expanded', 'false')
        dismissWithExit(closingPanel, () => closingPanel.remove(), 100)
        if (refocus && trigger && (typeof document.contains !== 'function' || document.contains(trigger))) trigger.focus()
        return true
    }

    function renderA1Section(item, staleInfo) {
        const id = item.approval_id
        const target = item.object_kind && item.object_id
            ? `${item.object_kind}:${item.object_id}`
            : (item.object_kind || item.object_id || '')
        const actionable = !staleInfo && canDecideA1(item)
        const jump = !staleInfo ? jumpTargetForA1(item) : null
        const busy = inFlight.has(id)
        const actionsHtml = staleInfo
            ? `<span class="rail-req-state">${esc(staleInfo.label)}</span>`
            : actionable
                ? `${jump ? `<button type="button" class="b" data-jump${busy ? ' disabled' : ''}>${tt('查看对话', 'Open thread')}</button>` : ''}`
                    + `<button type="button" class="b" data-deny${busy ? ' disabled' : ''}>${tt('拒绝', 'Deny')}</button>`
                    + `<button type="button" class="b pri" data-allow${busy ? ' disabled' : ''}>${tt('批准一次', 'Allow once')}</button>`
                : `<span class="rail-req-state">${tt('待审批', 'Pending')}</span>`
        return `<section class="rail-req-item${staleInfo ? ' is-stale' : ''}" data-source="a1" data-approval-id="${esc(id)}">`
            + `<div class="rail-req-top"><b>${esc(requesterLabel(item.requester_id))}</b>${item.action ? `<span class="rail-req-act">${esc(item.action)}</span>` : ''}</div>`
            + (target ? `<div class="rail-req-meta">${esc(target)}</div>` : '')
            + (item.scope_summary ? `<p class="rail-req-scope">${esc(item.scope_summary)}</p>` : '')
            + `<div class="rail-req-acts">${actionsHtml}</div></section>`
    }

    function renderLegacySection({ i, item }) {
        const actionable = canDecideLegacy()
        const actionsHtml = actionable
            ? `<button type="button" class="b" data-jump>${tt('查看对话', 'Open thread')}</button>`
                + `<button type="button" class="b" data-deny>${tt('拒绝', 'Deny')}</button>`
                + `<button type="button" class="b pri" data-allow>${tt('批准一次', 'Allow once')}</button>`
            : `<span class="rail-req-state">${tt('待审批', 'Pending')}</span>`
        return `<section class="rail-req-item" data-source="legacy">`
            + `<div class="rail-req-top"><b>${esc(i.name || i.id)}</b>${item.verb ? `<span class="rail-req-act">${esc(item.verb)}</span>` : ''}</div>`
            + `<p class="rail-req-scope">${esc(item.what || item.title || item.verb || '')}</p>`
            + `<div class="rail-req-acts">${actionsHtml}</div></section>`
    }

    function sync() {
        const a1Ids = new Set(a1Approvals.map(a => a.approval_id))
        const legacyRows = (app.identities || [])
            .filter(i => !i.moved)
            .flatMap(i => (legacyPending.get(i.id) || [])
                .filter(item => !a1Ids.has(item.approval_id || item.id))
                .map(item => ({ i, item })))
        const activeCount = a1Approvals.length + legacyRows.length
        badge('inbox', activeCount)
        badge('more', updateMod.menuItem(app))
        if (!panel) return
        const staleRows = [...staleA1.values()].filter(entry => !a1Ids.has(entry.item.approval_id))
        const signature = JSON.stringify({
            me: app.me?.participant_id || '',
            perms: app.me?.permissions || [],
            a1: a1Approvals,
            stale: staleRows.map(s => [s.item.approval_id, s.label]),
            legacy: legacyRows.map(({ i, item }) => [i.id, i.name, item]),
            busy: [...inFlight],
        })
        if (signature === previous) return
        previous = signature
        const cards = [
            ...a1Approvals.map(item => renderA1Section(item, null)),
            ...staleRows.map(entry => renderA1Section(entry.item, entry)),
            ...legacyRows.map(row => renderLegacySection(row)),
        ]
        panel.innerHTML = `<div class="rail-requests-head"><strong>${inboxLabel}</strong>${activeCount ? `<span class="rail-req-cnt">${activeCount}</span>` : ''}</div>`
            + (cards.join('') || `<p class="rail-req-empty">${tt('暂无待审批', 'No pending approvals')}</p>`)

        const a1ById = new Map(a1Approvals.map(item => [item.approval_id, item]))
        let legacyIdx = 0
        panel.querySelectorAll('section').forEach(section => {
            const source = section.dataset.source
            if (source === 'a1') {
                const id = section.dataset.approvalId
                const item = a1ById.get(id)
                if (!item) return
                section.onclick = async e => {
                    const button = e.target.closest('button')
                    if (!button || button.disabled) return
                    if (button.hasAttribute('data-jump')) {
                        const target = jumpTargetForA1(item)
                        close(false, { force: true })
                        if (target) return openWork(target.identity, target.chat)
                        return
                    }
                    if (!canDecideA1(item) || inFlight.has(id)) return
                    inFlight.add(id)
                    section.querySelectorAll('button').forEach(b => { b.disabled = true })
                    const key = pendingKeys.get(id) || makeIdempotencyKey(id)
                    pendingKeys.set(id, key)
                    const decision = button.hasAttribute('data-allow') ? 'approve' : 'deny'
                    const r = await decideApprovalFn(id, { decision }, key)
                    inFlight.delete(id)
                    if (r && r.ok) {
                        pendingKeys.delete(id)
                        a1Approvals = a1Approvals.filter(row => row.approval_id !== id)
                        sync()
                        if (typeof app.refreshList === 'function') await app.refreshList()
                        return
                    }
                    if (r && (r.status === 410 || r.status === 409 || r.code === 'gone' || r.code === 'conflict')) {
                        pendingKeys.delete(id)
                        a1Approvals = a1Approvals.filter(row => row.approval_id !== id)
                        staleA1.set(id, {
                            item,
                            label: (r.status === 410 || r.code === 'gone') ? tt('已失效', 'Expired') : tt('已处理', 'Handled'),
                        })
                        sync()
                        scheduleRefreshApprovals()
                        return
                    }
                    pendingKeys.delete(id)
                    section.querySelectorAll('button').forEach(b => { b.disabled = false })
                    saidFn(r)
                }
                return
            }
            const row = legacyRows[legacyIdx++]
            if (!row) return
            const { i, item } = row
            section.onclick = async e => {
                const button = e.target.closest('button')
                if (!button || button.disabled) return
                if (button.hasAttribute('data-jump')) { close(false, { force: true }); return openWork(i.id, item.chat || 'main') }
                if (!canDecideLegacy()) return
                const disable = state => section.querySelectorAll('button').forEach(b => { b.disabled = state })
                disable(true)
                const r = await agentApi.answer(i.id, item.id, button.hasAttribute('data-allow'))
                if (!r || !r.ok) { disable(false); return saidFn(r) }
                legacyPending.set(i.id, (legacyPending.get(i.id) || []).filter(entry => entry.id !== item.id))
                sync()
                if (typeof app.refreshList === 'function') await app.refreshList()
            }
        })
    }

    async function refreshApprovals() {
        if (disposed) return a1Approvals
        const res = await approvalsFn('pending')
        if (disposed) return a1Approvals
        if (res && Array.isArray(res.approvals)) {
            a1Approvals = res.approvals.filter(item => item && item.approval_id && item.status === 'pending')
            for (const item of a1Approvals) staleA1.delete(item.approval_id)
            sync()
        }
        return a1Approvals
    }

    function scheduleRefreshApprovals() {
        if (disposed) return
        if (debounceMs <= 0) {
            void refreshApprovals()
            return
        }
        clearTimeout(refreshTimer)
        refreshTimer = setTimeout(() => {
            refreshTimer = null
            void refreshApprovals()
        }, debounceMs)
    }

    function take(found) {
        for (const [id, rows] of Object.entries(found || {})) legacyPending.set(id, rows)
        sync()
    }

    function onEvent(evt) {
        if (disposed || !evt || typeof evt !== 'object') return
        const type = evt.type
        if (type === 'profile.updated') {
            const myId = app.me?.participant_id
            const targetId = evt.target?.id || evt.actor_id
            if (!myId || targetId !== myId) return
            const p = evt.payload || {}
            app.me = {
                ...(app.me || {}),
                ...(p.display_name ? { display_name: p.display_name } : {}),
                ...(typeof p.bio === 'string' ? { bio: p.bio } : {}),
                ...(p.avatar && typeof p.avatar === 'object' ? { avatar: p.avatar } : {}),
            }
            if (p.display_name || typeof p.bio === 'string') {
                app.ownerProfile = {
                    ...(app.ownerProfile || {}),
                    ...(p.display_name ? { owner_name: p.display_name } : {}),
                    ...(typeof p.bio === 'string' ? { bio: p.bio } : {}),
                }
            }
            drawMe()
            return
        }
        if (type === 'presence.updated') {
            const myId = app.me?.participant_id
            const targetId = evt.target?.id || evt.actor_id
            if (!myId || targetId !== myId) return
            const nextPresence = evt.payload?.presence
            if (!nextPresence || typeof nextPresence !== 'object') return
            const curTs = Number(app.me?.presence?.updated_at || 0)
            const nextTs = Number(nextPresence.updated_at || 0)
            if (curTs > 0 && nextTs > 0 && nextTs < curTs) return
            app.me = {
                ...(app.me || {}),
                presence: { ...(app.me?.presence || {}), ...nextPresence },
            }
            drawMe()
            return
        }
        if (type === 'approval.requested' || type === 'approval.decided' || type === 'approval.expired') {
            if (panel && (type === 'approval.decided' || type === 'approval.expired')) {
                const targetId = evt.payload?.approval_id || evt.target?.id
                const hit = targetId ? a1Approvals.find(item => item.approval_id === targetId) : null
                if (hit) {
                    staleA1.set(targetId, {
                        item: hit,
                        label: type === 'approval.expired' ? tt('已失效', 'Expired') : tt('已处理', 'Handled'),
                    })
                }
            }
            scheduleRefreshApprovals()
        }
    }

    function inbox() {
        if (panel) return close(false, { force: true })
        panel = document.createElement('div')
        panel.className = 'rail-requests'
        panel.role = 'dialog'
        panel.setAttribute('aria-label', inboxLabel)
        panel.tabIndex = -1
        body.append(panel)
        trigger.setAttribute('aria-expanded', 'true')
        previous = null
        sync()
        void refreshApprovals()
        panel.focus()
        listener = new AbortController()
        const opts = { capture: true, signal: listener.signal }
        document.addEventListener('pointerdown', e => {
            if (!panel.contains(e.target) && !trigger.contains(e.target)) close()
        }, opts)
        window.addEventListener('keydown', e => {
            if (e.key === 'Escape') {
                if (isMenuOpen() || isPaletteOpen() || isDialogOpen() || isKeysStarted()) return
                e.preventDefault()
                e.stopPropagation()
                close(true)
                return
            }
            if (e.key === 'Tab') {
                if (isMenuOpen() || isPaletteOpen() || isDialogOpen()) return
                const focusables = [...panel.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])')]
                    .filter(n => !n.disabled && !n.hidden && n.type !== 'hidden' && (n.offsetParent === undefined || n.offsetParent !== null))
                if (!focusables.length) {
                    e.preventDefault()
                    panel.focus()
                    return
                }
                const first = focusables[0]
                const last = focusables[focusables.length - 1]
                const active = document.activeElement
                if (!panel.contains(active) || active === panel) {
                    e.preventDefault()
                    ;(e.shiftKey ? last : first).focus()
                } else if (e.shiftKey && active === first) {
                    e.preventDefault()
                    last.focus()
                } else if (!e.shiftKey && active === last) {
                    e.preventDefault()
                    first.focus()
                }
            }
        }, opts)
    }

    function dispose() {
        disposed = true
        clearTimeout(refreshTimer)
        refreshTimer = null
        close(false, { force: true })
    }

    trigger.onclick = inbox
    void refreshApprovals()
    return { sync, take, close, badge, inbox, onEvent, refreshApprovals, refreshMe: drawMe, dispose }
}
