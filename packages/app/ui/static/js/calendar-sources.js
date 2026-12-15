// Only the identities in the owner's picker can be selected. Names need not be unique.
export function calendarSources(identities) {
    const names = new Map(), counts = new Map()
    for (const { id, name, moved } of identities) {
        if (!id || moved || names.has(id)) continue
        const label = name || id
        names.set(id, label)
        counts.set(label, (counts.get(label) || 0) + 1)
    }
    return Array.from(names, ([id, label]) => ({ id, label: counts.get(label) > 1 ? `${label} (${id})` : label }))
}

// Keep the log- prefix used to match a search hit to the same event in a different range.
// Calendar IDs are local to an identity, so only the copies for display have scoped IDs.
export async function readCalendars(sources, read) {
    const calendars = await Promise.all(sources.map(({ id }) => read(id)))
    const unavailable = sources.filter((_, i) => !Array.isArray(calendars[i]?.entries)).map(s => s.label)
    if (unavailable.length) return { unavailable }
    const entries = sources.flatMap(({ id, label }, i) => calendars[i].entries.map(e => ({
        ...e, id: `${e.id}/${id}`, title: `${label} · ${e.title}`, source: id,
    })))
    return { entries: entries.sort((a, b) => a.start - b.start) }
}
