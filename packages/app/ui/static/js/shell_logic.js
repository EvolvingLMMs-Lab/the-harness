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
    for (const identity of identities) {
        if (!identity.id || identity.moved) continue
        const { name, id, model, role, persona, status } = identity
        rows.push({ kind: 'partner', identity, id, label: name || id,
            sub: status || role || labels.subOf?.(identity) || '',
            keywords: [id, model, role, persona, status] })
    }
    // An id tells two partners of one name apart, and is not shown for any other.
    for (const row of rows) if (row.kind === 'partner' && rows.some(r => r !== row && r.kind === 'partner' && r.label === row.label)) {
        row.sub = [row.sub, row.id].filter(Boolean).join(' · ')
    }
    return rows
}

export function matchingRows(rows, query) {
    const terms = query.trim().toLowerCase().split(/\s+/)
    return rows.filter(row => {
        const hay = [row.label, row.sub, ...(row.keywords || [])].join(' ').toLowerCase()
        return terms.every(t => hay.includes(t))
    })
}

export function calendarScope(entries, ownerOnly) {
    return ownerOnly ? entries.filter(e => e.by === 'owner' || (!e.by && e.who === 'owner')) : entries
}
