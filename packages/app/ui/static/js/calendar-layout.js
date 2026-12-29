// A day is drawn as the 24 hours of its clock. On the day the clocks change one of them does not happen, or happens twice, so a place
// is never counted in seconds since midnight. All in minutes and seconds; `day`: the midnight it begins with.
// Where a time is on the clock of `day`; past it, in the days that follow or came before.
export function minutesAt(day, time) {
    const at = new Date(time * 1000), midnight = new Date(at).setHours(0, 0, 0, 0) / 1000
    return Math.round((midnight - day) / 86400) * 1440 + at.getHours() * 60 + at.getMinutes() + at.getSeconds() / 60
}
// The time that is there; `was` where it is already there, which can be the second time that hour happens.
export function timeAt(day, minutes, was = null) {
    return was !== null && minutesAt(day, was) === minutes ? was : new Date(day * 1000).setHours(0, minutes, 0, 0) / 1000
}
// From one place to another. What begins in the hour that does not happen is as long as it is drawn.
export function stretchAt(day, from, to) {
    const start = timeAt(day, from), end = timeAt(day, to)
    return { start, end: end > start ? end : start + (to - from) * 60 }
}

// Time-grid layout in pixels: per-category burst folding, and overlaps side by side for as long as each has room for its title.
export const laneCapacity = (width, view) => Math.max(1, Math.min(view === 'week' ? 2 : 4, Math.floor(width / 72)))
// How many entries can stand beside each other in a column with a few characters of each title to be read.
export const sideBySide = (width) => Math.max(1, Math.floor(width / 42))
const byPosition = (a, b) => a.top - b.top || b.bottom - a.bottom

function lanes(items) {
    const positioned = []
    let cluster = [], ends = [], last = -Infinity
    const flush = () => {
        if (!cluster.length) return
        const cols = ends.length
        for (const item of cluster) item.of = cols
        positionCluster(cluster)
        positioned.push(...cluster)
        cluster = []; ends = []; last = -Infinity
    }
    for (const item of [...items].sort(byPosition)) {
        if (item.top >= last) flush()
        let lane = ends.findIndex((end) => end <= item.top)
        if (lane < 0) { lane = ends.length; ends.push(item.bottom) } else ends[lane] = item.bottom
        cluster.push({ ...item, lane })
        last = Math.max(last, item.bottom)
    }
    flush()
    return positioned
}

// Entries that overlap stand side by side; each one widens over the columns nothing beside it uses.
function positionCluster(cluster) {
    for (const item of cluster) {
        const beside = cluster.filter((p) => p.lane > item.lane && p.top < item.bottom && p.bottom > item.top)
        const next = beside.reduce((lane, p) => Math.min(lane, p.lane), item.of)
        item.leftPct = item.lane / item.of * 100
        item.widthPct = (next - item.lane) / item.of * 100
        item.zIndex = 1
    }
}

function foldCategory(items, category, otherItems, capacity, hour, dayBottom) {
    const out = []
    let burst = [], bottom = -Infinity, lastGroup = null
    const maxSpan = 3 * hour
    const ownerCap = Math.max(3, capacity + 1)

    const flush = (forcedSplit = false) => {
        if (!burst.length) return
        const [first] = burst
        const neighbors = otherItems.filter((item) => item.top < bottom && item.bottom > first.top)
        const together = lanes([...burst, ...neighbors]).reduce((max, item) => Math.max(max, item.of), 0)
        const dots = burst.filter((item) => item.dot)
        const crowdedDots = dots.some((item, i) => i > 0 && dots[i - 1].bottom > item.top)
        const shouldFold = category === 'owner'
            ? burst.length >= 4 && together > ownerCap
            : burst.length >= 3 || (burst.length >= 2 && (crowdedDots || together > capacity))
        if (!shouldFold) {
            out.push(...burst)
            lastGroup = null
        } else {
            const ranked = [...burst].sort((a, b) => a.priority - b.priority || byPosition(a, b))
            const reserved = Math.min(capacity - 1, lanes(neighbors).reduce((max, item) => Math.max(max, item.of), 0))
            // Keep directly actionable urgent/planned items outside when column room permits; never make a 1-entry group.
            const keep = category === 'owner'
                ? 0
                : Math.max(0, Math.min(capacity - reserved - 1, ranked.filter((item) => item.priority < 2).length, ranked.length - 2))
            const hidden = ranked.slice(keep).sort(byPosition)
            let top = Math.min(hidden[0].top, Math.max(0, dayBottom - 24))
            // Prevent consecutive same-category groups split by maxSpan from slightly overlapping and zigzagging.
            if (lastGroup && lastGroup._forcedSplit && top < lastGroup.bottom) {
                const clampedPrev = Math.max(lastGroup.top + 24, top - 2)
                if (clampedPrev <= top) lastGroup.bottom = clampedPrev
                else top = Math.min(lastGroup.bottom + 2, Math.max(0, dayBottom - 24))
            }
            const groupItem = {
                top,
                bottom: Math.min(dayBottom, Math.max(top + 24, ...hidden.map((item) => item.bottom))),
                category,
                priority: ranked[keep].priority,
                group: hidden.map((item) => item.entry),
                _forcedSplit: forcedSplit,
            }
            out.push(...ranked.slice(0, keep), groupItem)
            lastGroup = groupItem
        }
        burst = []; bottom = -Infinity
    }

    for (const item of [...items].sort(byPosition)) {
        if (burst.length) {
            if (item.top >= bottom) flush(false)
            else if (item.top >= burst[0].top + maxSpan) flush(true)
        }
        burst.push(item)
        bottom = Math.max(bottom, item.bottom)
    }
    flush(false)
    for (const item of out) delete item._forcedSplit
    return out
}

export function layoutTimed(items, capacity, hour, dayBottom, most = Infinity) {
    // Long entries stay on the time axis without gluing successive bursts together.
    const long = [], byCategory = new Map()
    for (const item of items) {
        if (item.bottom - item.top >= 2 * hour) {
            long.push(item)
        } else {
            const cat = item.category || 'own'
            if (!byCategory.has(cat)) byCategory.set(cat, [])
            byCategory.get(cat).push(item)
        }
    }
    const ORDER = ['owner', 'own', 'learn']
    const categories = [...byCategory.keys()].sort((a, b) => {
        const ia = ORDER.indexOf(a), ib = ORDER.indexOf(b)
        return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b)
    })
    const visible = [...long]
    for (let i = 0; i < categories.length; i++) {
        const cat = categories[i]
        const rest = categories.slice(i + 1).flatMap((other) => byCategory.get(other))
        visible.push(...foldCategory(byCategory.get(cat), cat, [...visible, ...rest], capacity, hour, dayBottom))
    }
    return lanes(foldCrowded(visible, most))
}

// Where more than `most` entries go on at one time, those that matter least there become one block that names them.
function foldCrowded(items, most) {
    const all = [...items].sort(byPosition)
    for (;;) {
        const crowd = all.map(({ top }) => all.filter((item) => item.top <= top && item.bottom > top)).find((some) => some.length > most)
        if (!crowd) return all
        const height = (item) => item.bottom - item.top
        const one = crowd.sort((a, b) => b.priority - a.priority || height(a) - height(b)).slice(0, crowd.length - most + 1)
        const entries = one.flatMap((item) => item.group || [item.entry])
        const block = {
            top: Math.min(...one.map((item) => item.top)), bottom: Math.max(...one.map((item) => item.bottom)),
            priority: Math.min(...one.map((item) => item.priority)),
            category: one.every((item) => item.category === one[0].category) ? one[0].category : 'mixed', group: entries,
        }
        all.splice(0, all.length, ...[...all.filter((item) => !one.includes(item)), block].sort(byPosition))
    }
}
