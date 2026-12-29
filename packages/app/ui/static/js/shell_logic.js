import { GLOBAL_SECTIONS, sectionName, tt } from './i18n.js'

// These positions also drive the shortcut registry and the rail.
export const SHELL_PAGES = [
    ['messages', '消息', 'Messages'], ['work', '工作区', 'Workspace'],
    ['calendar', '日历', 'Calendar'], ['customize', '自定义', 'Customize'],
    ['moments', '动态', 'Moments'],
].map(([id, zh, en], i) => ({ id, zh, en, keys: ['mod+' + (i + 1)] }))

// What a partner is made of, each on its own page of Customize. A page with no name of its own is a
// settings page, named by sectionName. The Settings overlay holds the rest: the pages of this computer.
export const CUSTOMIZE_TABS = [
    ['appearance', 'image', '形象', 'Look'], ['profile', 'user'],
    null,
    ['tree', 'branch', '行为树', 'Behavior tree'], ['memory', 'archive', '记忆', 'Memory'],
    null,
    ['tools', 'shield'], ['modules', 'plugins', '模块', 'Modules'], ['channels', 'chat'], ['budget', 'clock'], ['usage', 'chart'],
]
const PARTNER_PAGES = CUSTOMIZE_TABS.filter(t => t && !t[2]).map(t => t[0])
export const isPartnerPage = id => PARTNER_PAGES.includes(id)
// Every page that a search can open, under where it is: with those of a partner, or with those of this computer.
export const pages = () => [
    ...CUSTOMIZE_TABS.filter(Boolean).map(([id, icon, zh, en]) => ({ id, icon, partner: true, title: `${tt('自定义', 'Customize')} › ${zh ? tt(zh, en) : sectionName(id)}`, also: `customize ${id} ${zh || ''} ${en || ''}` })),
    ...GLOBAL_SECTIONS.map(([id, zh, en]) => ({ id, icon: 'settings', partner: false, title: `${tt('设置', 'Settings')} › ${sectionName(id)}`, also: `settings ${zh} ${en}` })),
]

// Special scopes have no identity id. Even a partner named "all" remains addressable.
export function pickerRows(identities, calendar, labels) {
    const rows = calendar ? [
        { kind: 'all', label: labels.all, sub: labels.allSub },
        { kind: 'owner', label: labels.me, sub: labels.meSub },
    ] : []
    for (const identity of identities) {
        if (!identity.id || identity.moved) continue
        const { name, id, model, role, status } = identity
        rows.push({ kind: 'partner', identity, id, label: name || id,
            sub: labels.doing?.(identity) || status || role || labels.model?.(identity) || '',
            keywords: [id, model, role, status] })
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
