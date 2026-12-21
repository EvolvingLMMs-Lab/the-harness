// Pure state-transformation & contract helpers for Ghost Bot v2 Unified Desktop Shell.
// Zero top-level DOM side effects so Node unit/contract tests can import cleanly.

export const SHELL_PAGES = [
    { id: 'messages', zh: '消息', en: 'Messages', shortcut: 'Ctrl+1' },
    { id: 'work', zh: '工作区', en: 'Workspace', shortcut: 'Ctrl+2' },
    { id: 'calendar', zh: '日历', en: 'Calendar', shortcut: 'Ctrl+3' },
    { id: 'customize', zh: '自定义', en: 'Customize', shortcut: 'Ctrl+4' },
    { id: 'moments', zh: '动态', en: 'Moments', shortcut: 'Ctrl+5' },
]

export const QUICK_REACTIONS = ['👍', '❤️', '😂', '😮', '🎉']

export const MAX_UNREAD_MOMENT_AUTHORS = 5

export function lastMessagePreview(thread, draftText = '') {
    const draft = String(draftText || '').trim()
    if (draft) {
        return { prefix: '[草稿]', prefixKind: 'draft', text: draft }
    }
    const text = String((thread && thread.preview) || '').trim()
    if (!text) return { prefix: '', prefixKind: '', text: '暂无消息' }
    if (thread && thread.mention_me) {
        return { prefix: '[有人@你]', prefixKind: 'mention', text }
    }
    if (thread && thread.muted && Number(thread.unread || 0) > 0) {
        return { prefix: `[${Number(thread.unread)}条]`, prefixKind: 'muted_unread', text }
    }
    return { prefix: '', prefixKind: '', text }
}

export function sortAndFilterThreads(threads = [], drafts = {}, query = '') {
    const q = String(query || '').trim().toLowerCase()
    const visible = (Array.isArray(threads) ? threads : []).filter((t) => {
        if (!t || t.hidden) return false
        if (!q) return true
        const title = String(t.title || '').toLowerCase()
        const sub = String(t.subtitle || '').toLowerCase()
        const prev = lastMessagePreview(t, drafts[t.id]).text.toLowerCase()
        return title.includes(q) || sub.includes(q) || prev.includes(q)
    })
    return visible.sort((a, b) => {
        if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1
        const diff = Number(b.updated_ts || 0) - Number(a.updated_ts || 0)
        if (diff !== 0) return diff
        return String(a.title || a.id).localeCompare(String(b.title || b.id))
    })
}

export function computeUnreadMessagesCount(threads = []) {
    return (Array.isArray(threads) ? threads : [])
        .filter((t) => t && !t.hidden && !t.muted)
        .reduce((sum, t) => sum + Math.max(0, Number(t.unread || 0)), 0)
}

export function getUnreadMomentAuthors(posts = [], readWatermarks = {}, maxCount = MAX_UNREAD_MOMENT_AUTHORS) {
    const wm = readWatermarks && typeof readWatermarks === 'object' ? readWatermarks : {}
    const seen = new Set()
    const out = []
    for (const m of (Array.isArray(posts) ? posts : [])) {
        if (!m || !m.author_id || m.author_id === 'owner' || m.author_id === '_owner') continue
        if (seen.has(m.author_id)) continue
        seen.add(m.author_id)
        if (wm[m.author_id] === m.id) continue
        out.push({
            author_id: m.author_id,
            author_name: m.author_name || m.author_id,
            moment_id: m.id,
            created_at: m.created_at || 0,
            location: m.location || '',
        })
        if (out.length >= maxCount) break
    }
    return out
}

export function filterMomentsByAuthor(posts = [], authorId = null) {
    const list = Array.isArray(posts) ? posts : []
    if (!authorId) return list
    return list.filter((m) => m && m.author_id === authorId)
}

export function filterAgentPickerItems(identities = [], {
    query = '',
    includeAll = false,
    includeMe = false,
    owner = { owner_name: '主人' },
    labels = { all: '全部', allSub: '全部成员', me: '我', active: '在线' },
} = {}) {
    const q = String(query || '').trim().toLowerCase()
    const specials = []
    if (includeAll) {
        const hay = `全部 all ${labels.all} ${labels.allSub}`.toLowerCase()
        if (!q || hay.includes(q)) {
            specials.push({ id: 'all', kind: 'all', label: labels.all, sub: labels.allSub, monogram: '全' })
        }
    }
    if (includeMe) {
        const uName = (owner && owner.owner_name) || '主人'
        const hay = `我 me owner ${uName}`.toLowerCase()
        if (!q || hay.includes(q)) {
            specials.push({
                id: '_owner',
                kind: 'owner',
                label: labels.me,
                sub: uName,
                owner,
            })
        }
    }
    const agents = (Array.isArray(identities) ? identities : [])
        .filter((c) => c && !c.moved)
        .filter((c) => {
            if (!q) return true
            const hay = `${c.name || ''} ${c.id || ''} ${c.model || ''}`.toLowerCase()
            return hay.includes(q)
        })
        .map((c) => ({
            id: c.id,
            kind: 'agent',
            label: c.name || c.id,
            sub: c.id !== (c.name || c.id) ? c.id : (labels.active || ''),
            identity: c,
        }))
    return { specials, agents }
}

export function pageByShortcutKey(key) {
    const idx = Number(key) - 1
    if (idx >= 0 && idx < SHELL_PAGES.length) return SHELL_PAGES[idx].id
    return null
}
