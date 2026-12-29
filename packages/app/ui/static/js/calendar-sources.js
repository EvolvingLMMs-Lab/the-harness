// Only the identities in the owner's picker can be selected. Names need not be unique.
export function calendarSources(identities) {
    const names = new Map(), counts = new Map()
    for (const { id, name, moved } of identities) {
        if (!id || moved || names.has(id)) continue
        const label = name || id
        names.set(id, label)
        counts.set(label, (counts.get(label) || 0) + 1)
    }
    // Reserve literal names first, even when they look like generated labels.
    const used = new Set(names.values())
    return Array.from(names, ([id, name]) => {
        if (counts.get(name) === 1) return { id, label: name }
        const base = `${name} (${id})`
        let label = base
        for (let n = 2; used.has(label); n++) label = `${base} #${n}`
        used.add(label)
        return { id, label }
    })
}

// Calendar ids are local to an identity: an entry is told apart by its `source` and its id. `label` names whose it is.
export async function readCalendars(sources, read) {
    const calendars = await Promise.all(sources.map(({ id }) => read(id)))
    const unavailable = sources.filter((_, i) => !Array.isArray(calendars[i]?.entries)).map(s => s.label)
    if (unavailable.length) return { unavailable }
    const entries = sources.flatMap(({ id, label }, i) => calendars[i].entries.map(e => ({ ...e, source: id, label })))
    return { entries: entries.sort((a, b) => a.start - b.start) }
}
