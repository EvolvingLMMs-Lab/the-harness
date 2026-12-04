// Unified Inbox ("Priority") model and renderer for the left sidebar.
// Single source of truth consumed by sidebar.js & app.js:
// aggregates pending approvals, plan approvals, failed turns, unread replies, and active runs
// into a flat priority-ordered thread queue (Codex Desktop / T3 Code inbox pattern).
import { esc, tt } from './i18n.js'
import { icon } from './icons.js'
import { empty, ic } from './ui.js'

function cleanProjectName(place) {
    if (!place) return ''
    return String(place.title || place.id || '').replace(/^(folder|ssh)\s*·\s*/i, '').trim()
}

export function markableReadChats(chats = [], currentChat = null) {
    return (Array.isArray(chats) ? chats : []).filter(
        (c) => c && !c.archived && c.chat !== currentChat && !!(c.unread || c.last_error),
    )
}

export function buildInboxModel({
    chats = [],
    approvals = [],
    places = [],
    busy = null,
    currentChat = null,
    filter = 'all',
    isHidden = null,
} = {}) {
    const busySet = busy instanceof Set ? busy : new Set(Array.isArray(busy) ? busy : [])
    const placeMap = new Map((Array.isArray(places) ? places : []).map((p) => [p.id, p]))
    const approvalsByChat = new Map()
    for (const a of (Array.isArray(approvals) ? approvals : [])) {
        if (!a) continue
        const cid = a.chat || 'main'
        if (!approvalsByChat.has(cid)) approvalsByChat.set(cid, [])
        approvalsByChat.get(cid).push(a)
    }

    const allChats = Array.isArray(chats) ? chats : []
    const chatMap = new Map(allChats.filter((c) => c && c.chat).map((c) => [c.chat, c]))
    const seen = new Set()
    const items = []

    const addChat = (c) => {
        if (!c || !c.chat || seen.has(c.chat) || c.archived) return
        seen.add(c.chat)
        const pending = approvalsByChat.get(c.chat) || []
        const approvalCount = Math.max(pending.length, Number(c.approval_count || 0))
        const hasApproval = approvalCount > 0 || c.waiting === 'approval'
        const hasPlan = !!c.needs_plan_approval
        const hasError = !!(c.last_error && c.chat !== currentChat)
        const waitingDesktop = c.waiting === 'desktop' && !hasApproval
        const isBusy = !!(c.busy || busySet.has(c.chat))
        const isUnread = !!(c.unread && c.chat !== currentChat)

        const actionable = hasApproval || hasPlan || hasError || waitingDesktop || isUnread
        if (!actionable && !isBusy) return
        if (!actionable && typeof isHidden === 'function' && isHidden(c)) return

        let status = 'busy'
        let rank = 5
        if (hasApproval) { status = 'approval'; rank = 0 }
        else if (hasPlan) { status = 'plan'; rank = 1 }
        else if (hasError) { status = 'error'; rank = 2 }
        else if (waitingDesktop) { status = 'desktop'; rank = 3 }
        else if (isUnread) { status = 'unread'; rank = 4 }

        const firstApproval = pending[0] || null
        let preview = ''
        if (hasApproval && firstApproval) {
            const titleObj = firstApproval.title
            const titleText = titleObj && typeof titleObj === 'object'
                ? String(titleObj.zh || titleObj.en || '').trim()
                : String(titleObj || '').trim()
            const targetText = String(firstApproval.target || '').trim()
            preview = (titleText && targetText && targetText.toLowerCase() !== titleText.toLowerCase())
                ? `${titleText} · ${targetText}`
                : (titleText || targetText || String(firstApproval.what || firstApproval.verb || '').trim())
        } else if (hasError) {
            preview = String(c.last_error || c.preview || '').trim()
        } else {
            preview = String(c.preview || '').trim()
        }

        const place = c.place ? placeMap.get(c.place) : null
        const projectLabel = cleanProjectName(place)
        const parentRow = c.parent_chat ? chatMap.get(c.parent_chat) : null
        const parentLabel = parentRow
            ? (parentRow.kind === 'main' ? tt('主对话', 'Main') : String(parentRow.title || parentRow.chat))
            : ''
        const oldestApprovalAt = pending.length
            ? Math.min(...pending.map((a) => Number(a.created || 0) || Infinity))
            : Infinity

        items.push({
            chat: c.chat,
            row: c,
            status,
            rank,
            approvalCount,
            hasApproval,
            hasPlan,
            hasError,
            isUnread,
            isBusy,
            autonomous: pending.some((a) => a.authority === 'own'),
            ids: pending.map((a) => a.id || a.code).filter(Boolean),
            codes: pending.map((a) => a.id || a.code).filter(Boolean),
            preview,
            projectLabel,
            parentLabel,
            projectKind: place ? place.kind : null,
            updated: Number(c.updated || 0),
            oldestApprovalAt,
        })
    }

    for (const c of allChats) addChat(c)

    // Ensure pending approvals for a chat not yet in the chat list are never dropped.
    for (const [cid, list] of approvalsByChat.entries()) {
        if (seen.has(cid) || !list.length) continue
        addChat({
            chat: cid,
            kind: cid === 'main' ? 'main' : 'new',
            title: cid === 'main' ? 'Main conversation' : cid,
            place: list[0].place || null,
            updated: Number(list[0].created || 0),
            waiting: 'approval',
            approval_count: list.length,
        })
    }

    items.sort((a, b) => {
        if (a.rank !== b.rank) return a.rank - b.rank
        if (a.rank === 0 && a.oldestApprovalAt !== b.oldestApprovalAt) {
            return a.oldestApprovalAt - b.oldestApprovalAt
        }
        return b.updated - a.updated
    })

    const approvalItems = items.filter((it) => it.hasApproval)
    const planItems = items.filter((it) => !it.hasApproval && it.hasPlan)
    const errorItems = items.filter((it) => it.hasError)
    const unreadItems = items.filter((it) => it.isUnread)
    const attentionItems = items.filter((it) => it.isUnread || it.hasError)

    const pendingApprovalTotal = approvals.length
        ? approvals.length
        : approvalItems.reduce((acc, it) => acc + Math.max(1, it.approvalCount), 0)
    const decisionCount = pendingApprovalTotal + planItems.length
    const badgeKind = decisionCount > 0 ? 'approval' : attentionItems.length > 0 ? 'unread' : 'none'
    const badgeCount = decisionCount > 0 ? decisionCount : attentionItems.length

    let visible = items
    if (filter === 'approval') visible = items.filter((it) => it.hasApproval || it.hasPlan)
    else if (filter === 'unread') visible = items.filter((it) => it.isUnread)

    return {
        items: visible,
        allItems: items,
        counts: {
            total: items.length,
            approvals: pendingApprovalTotal,
            plans: planItems.length,
            errors: errorItems.length,
            unread: unreadItems.length,
        },
        badge: {
            kind: badgeKind,
            count: badgeCount,
            label: badgeCount > 9 ? '9+' : badgeCount > 0 ? String(badgeCount) : '',
        },
    }
}

export function renderInboxHtml(model, {
    currentChat = null,
    view = 'chat',
    section = null,
    filter = 'all',
    titleOf = (c) => (c.kind === 'main' ? tt('主对话', 'Main') : c.title || c.chat),
} = {}) {
    const filterLabels = {
        approval: tt('仅待批准', 'Approvals'),
        unread: tt('仅未读', 'Unread'),
    }
    const countBadge = model.counts.total > 0 ? `<span class="inbox-head-cnt">${model.counts.total}</span>` : ''
    const header = `<div class="pg-sec inbox-head"><span>${tt('优先事项', 'Priority')}${countBadge}</span>`
        + `<span class="sec-acts">${ic('sliders', tt('收件箱筛选', 'Inbox options'), { act: 'inbox-menu', cls: filter !== 'all' ? 'filter-btn on' : 'filter-btn' })}</span></div>`

    const filterBar = filter !== 'all'
        ? `<div class="pg-filter-bar"><span>${esc(filterLabels[filter] || filter)}</span><button type="button" data-act="inbox-filter-reset">${tt('重置', 'Reset')}</button></div>`
        : ''

    if (!model.items.length) {
        const msg = filter === 'approval'
            ? tt('暂无待批准项', 'No pending approvals')
            : filter === 'unread'
                ? tt('暂无未读对话', 'No unread conversations')
                : tt('暂无待处理事项', 'All caught up')
        return header + filterBar + empty(msg, '')
    }

    const rowsHtml = model.items.map((it) => {
        const c = it.row
        const shown = view === 'chat' && !section && c.chat === currentChat
        const name = titleOf(c)
        let statusHtml = ''
        if (it.status === 'approval') {
            const lbl = it.approvalCount > 1 ? tt(`待批准 ${it.approvalCount}`, `Approval ${it.approvalCount}`) : tt('待批准', 'Approval')
            statusHtml = `<span class="inbox-st is-wait">${esc(lbl)}</span>`
        } else if (it.status === 'plan') {
            statusHtml = `<span class="inbox-st is-wait">${esc(tt('待确认', 'Plan'))}</span>`
        } else if (it.status === 'error') {
            statusHtml = `<span class="inbox-st is-err">${esc(tt('失败', 'Failed'))}</span>`
        } else if (it.status === 'desktop') {
            statusHtml = `<span class="inbox-st is-wait">${esc(tt('等待桌面', 'Desktop'))}</span>`
        } else if (it.status === 'unread') {
            statusHtml = `<span class="inbox-st is-dot"><span class="dot"></span></span>`
        } else if (it.status === 'busy') {
            statusHtml = `<span class="inbox-st is-busy" aria-label="${tt('运行中', 'Running')}">⠿</span>`
        }

        const hasTextStatus = it.status === 'approval' || it.status === 'plan' || it.status === 'error' || it.status === 'desktop'
        const ctxTag = it.parentLabel || it.projectLabel
        const projHtml = ctxTag && !hasTextStatus
            ? `<span class="inbox-proj" title="${esc(ctxTag)}">${esc(ctxTag)}</span>`
            : ''
        const autoTag = it.autonomous && it.status === 'approval'
            ? `<span class="inbox-auto">${esc(tt('自主', 'Auto'))}</span>`
            : ''
        const parentPrefix = it.parentLabel && hasTextStatus
            ? `<span class="inbox-parent">${esc(it.parentLabel)} ›</span>`
            : ''
        const subHtml = it.preview
            ? `${autoTag}${parentPrefix}<span class="inbox-sub">${esc(it.preview)}</span>`
            : it.parentLabel
                ? `<span class="inbox-sub is-proj">${esc(it.parentLabel)}</span>`
                : it.projectLabel
                    ? `<span class="inbox-sub-ic">${icon(it.projectKind === 'ssh' ? 'server' : 'folder', 11)}</span><span class="inbox-sub is-proj">${esc(it.projectLabel)}</span>`
                    : ''

        return `<div class="pg-row inbox-row${shown ? ' on' : ''}" data-chat="${esc(c.chat)}">`
            + `<button type="button" class="pg-chat inbox-item${shown ? ' on' : ''}${it.isUnread && !shown ? ' unread' : ''}${it.status === 'approval' || it.status === 'plan' ? ' waiting' : ''}" data-act="chat-open" data-arg="${esc(c.chat)}"${shown ? ' aria-current="page"' : ''}>`
            + `<span class="inbox-l1"><span class="inbox-name">${esc(name)}</span>${projHtml}${statusHtml}</span>`
            + (subHtml ? `<span class="inbox-l2">${subHtml}</span>` : '')
            + `</button>`
            + (c.kind === 'main' ? '' : ic('more', tt(`“${name}”的菜单`, `Menu of "${name}"`), { act: 'chat-menu', cls: 'more', attrs: `data-arg="${esc(c.chat)}"` }))
            + `</div>`
    }).join('')

    return header + filterBar + rowsHtml
}
