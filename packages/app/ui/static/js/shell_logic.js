// These positions also drive the shortcut registry and the rail.
export const SHELL_PAGES = [
    ['messages', '消息', 'Messages'], ['work', '工作区', 'Workspace'],
    ['calendar', '日历', 'Calendar'], ['customize', '自定义', 'Customize'],
    ['moments', '动态', 'Moments'],
].map(([id, zh, en], i) => ({ id, zh, en, keys: ['mod+' + (i + 1)] }))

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
            sub: [role || model, name !== id && id].filter(Boolean).join(' · '),
            keywords: [id, model, role, persona, status] })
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
