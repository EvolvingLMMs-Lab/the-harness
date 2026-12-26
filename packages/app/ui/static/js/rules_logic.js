// The instruction files that /api/app/rules lists, in groups, and a key for each.

export function ruleKey(file) {
    if (!file) return ''
    return file.workspace ? `workspace:${file.workspace}:${file.name}` : `${file.scope}:${file.name}`
}

export function collectRuleGroups(got, { labels = {} } = {}) {
    const files = (got && got.files) || []
    const groups = files.length ? [{ id: 'global', label: labels.global || 'Global', items: files }] : []
    for (const one of (got && got.workspaces) || []) {
        groups.push({ id: `workspace:${one.workspace}`, label: `${labels.workspace || 'Workspace'} · ${one.title}`, items: one.files })
    }
    return { groups, flat: groups.flatMap((g) => g.items) }
}
