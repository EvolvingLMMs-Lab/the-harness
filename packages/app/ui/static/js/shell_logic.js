import { isIdentityPage } from './settings_logic.js'

// These positions also drive the shortcut registry and the rail.
export const SHELL_PAGES = [
    ['messages', '消息', 'Messages'], ['work', '工作区', 'Workspace'],
    ['calendar', '日历', 'Calendar'], ['customize', '自定义', 'Customize'],
    ['moments', '动态', 'Moments'],
].map(([id, zh, en], i) => ({ id, zh, en, keys: ['mod+' + (i + 1)] }))

// What a partner is made of, each on its own page of Customize (aligned with handbook 1.6 §4).
// Settings pages with no explicit title here are strictly the `scope="identity"` pages from
// src/harness/settings.py (CATALOG_PAGES). Global pages (including rules, skills, mcp, packages)
// belong solely to More -> Settings.
export const CUSTOMIZE_TABS = [
    ['appearance', 'image', '形象装扮', 'Appearance'],
    ['profile', 'user'],
    ['access', 'sliders'],
    ['learned', 'archive'],
    ['channels', 'chat'],
    ['budget', 'clock'],
    ['usage', 'chart'],
    null,
    ['modules', 'plugins', '模块与扩展', 'Modules & Extensions'],
    ['tree', 'branch', '行为树', 'Behavior tree'],
]
export const isPartnerPage = (id) => isIdentityPage(id)

// Special scopes have no identity id. Even a partner named "all" remains addressable.
export function pickerRows(identities, calendar, labels) {
    const rows = calendar ? [
        { kind: 'all', label: labels.all, sub: labels.allSub },
        { kind: 'owner', label: labels.me, sub: labels.meSub },
    ] : []
    const nameCounts = new Map()
    for (const identity of identities) {
        if (!identity.id || identity.moved) continue
        const { name, id, model, role, persona, status } = identity
        const label = name || id
        const rawStatus = String(status || '').trim()
        const visibleStatus = rawStatus && !/^(active|online|idle|ready)$/i.test(rawStatus) ? rawStatus : ''
        nameCounts.set(label, (nameCounts.get(label) || 0) + 1)
        rows.push({ kind: 'partner', identity, id, label,
            sub: visibleStatus || role || labels.subOf?.(identity) || '',
            keywords: [id, model, role, persona, status] })
    }
    // An id tells two partners of one name apart, and is not shown for any other.
    for (const row of rows) if (row.kind === 'partner' && (nameCounts.get(row.label) || 0) > 1) {
        row.sub = [row.sub, row.id].filter(Boolean).join(' · ')
    }
    return rows
}

const searchIndex = new WeakMap()

function rowHaystack(row) {
    const cached = searchIndex.get(row)
    if (cached && cached.label === row.label && cached.sub === row.sub) return cached.hay
    const hay = [row.label, row.sub, ...(row.keywords || [])].filter(Boolean).join(' ').toLowerCase()
    searchIndex.set(row, { label: row.label, sub: row.sub, hay })
    return hay
}

export function matchingRows(rows, query) {
    const trimmed = String(query || '').trim().toLowerCase()
    if (!trimmed) return rows
    const terms = trimmed.split(/\s+/)
    return rows.filter(row => {
        const hay = rowHaystack(row)
        return terms.every(t => hay.includes(t))
    })
}

export function calendarScope(entries, mineOnly, meId = 'owner') {
    if (!mineOnly) return entries
    const target = String(meId || 'owner')
    return entries.filter(e =>
        e.by === target
        || (!e.by && e.who === target)
        || (target && (e.owner_id === target || e.participant_id === target))
    )
}

// Resolve initial unified shell route from URL query params (`?view=...&chat=...`),
// ensuring restart restoration honors explicit views (`messages`, `moments`, `calendar`,
// `customize[:tab]`, `settings[:section]`) even when a fallback `chat` param is present.
export function resolveInitialRoute(view, chat) {
    const rawView = String(view || '').trim()
    const rawChat = String(chat || '').trim()
    if (rawView === 'messages' || rawView.startsWith('commons')) {
        return { page: 'messages', tab: null, settings: null, chat: rawChat || null }
    }
    if (rawView === 'moments') {
        return { page: 'moments', tab: null, settings: null, chat: rawChat || null }
    }
    if (rawView === 'calendar') {
        return { page: 'calendar', tab: null, settings: null, chat: rawChat || null }
    }
    if (rawView === 'tree') {
        return { page: 'customize', tab: 'tree', settings: null, chat: rawChat || null }
    }
    if (rawView === 'customize' || rawView.startsWith('customize:')) {
        const sub = rawView.includes(':') ? rawView.slice(rawView.indexOf(':') + 1).trim() : ''
        return { page: 'customize', tab: sub || 'appearance', settings: null, chat: rawChat || null }
    }
    if (rawView.startsWith('customizations')) {
        const sub = rawView.includes(':') ? rawView.slice(rawView.indexOf(':') + 1).trim() : ''
        return { page: 'customize', tab: sub || 'tree', settings: null, chat: rawChat || null }
    }
    if (rawView.startsWith('settings')) {
        const sec = rawView.includes(':') ? rawView.slice(rawView.indexOf(':') + 1).trim() : ''
        if (sec === 'packages') {
            return { page: 'customize', tab: 'modules', settings: null, chat: rawChat || null }
        }
        return { page: rawChat ? 'work' : 'messages', tab: null, settings: sec || 'general', chat: rawChat || null }
    }
    if (rawChat) {
        return { page: 'work', tab: null, settings: null, chat: rawChat }
    }
    return { page: 'messages', tab: null, settings: null, chat: null }
}

// Pick an active (non-retired) partner identity to anchor `/api/agent/pulse` so runtime
// and approval updates never freeze when the active Workspace identity is null or retired.
export function resolvePulseIdentity(identity, identities = []) {
    if (identity && identity.id && !identity.moved) return identity.id
    const active = (Array.isArray(identities) ? identities : []).find((i) => i && i.id && !i.moved)
    return active ? active.id : null
}
