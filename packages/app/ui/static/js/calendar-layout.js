// Time-grid layout in pixels: per-category burst folding, and overlaps side by side.
export const laneCapacity = (width, view) => Math.max(1, Math.min(view === 'week' ? 2 : 4, Math.floor(width / 72)))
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

export function layoutTimed(items, capacity, hour, dayBottom) {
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
    return lanes(visible)
}
