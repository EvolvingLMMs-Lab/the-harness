// Time-grid layout in pixels: per-category burst folding and Google Calendar-style cascading overlap.
export const laneCapacity = (width, view) => Math.max(1, Math.min(view === 'week' ? 2 : 4, Math.floor(width / 72)))
const byPosition = (a, b) => a.top - b.top || b.bottom - a.bottom
const STAGGER_PX = 18
const MAX_CASCADE_PCT = 42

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

// Google Calendar-style overlap within one connected overlap cluster:
// - Items starting within STAGGER_PX of each other split their horizontal band side-by-side so titles never collide.
// - Items starting >= STAGGER_PX below earlier overlapping items cascade forward with a slight left indent and rising
//   z-index, letting the earlier card stay nearly full width so titles remain legible in narrow week columns.
function positionCluster(cluster) {
    const ordered = [...cluster].sort((a, b) => a.top - b.top || a.lane - b.lane)
    const rowGroups = []
    const placed = []
    for (const item of ordered) {
        const overlapping = placed.filter((p) => p.bottom > item.top && p.top < item.bottom)
        const coStart = overlapping.filter((p) => item.top - p.top < STAGGER_PX)
        const above = overlapping.filter((p) => item.top - p.top >= STAGGER_PX)
        let rg
        if (coStart.length) {
            rg = coStart.reduce((best, p) => (p._rg.depth > best._rg.depth ? p : best), coStart[0])._rg
            rg.members.push(item)
        } else {
            const depth = above.length ? 1 + Math.max(...above.map((p) => p._rg.depth)) : 0
            rg = { depth, members: [item] }
            rowGroups.push(rg)
        }
        item._rg = rg
        placed.push(item)
    }
    const maxDepth = rowGroups.reduce((m, rg) => Math.max(m, rg.depth), 0)
    const step = maxDepth ? Math.min(14, Math.floor(MAX_CASCADE_PCT / maxDepth)) : 0
    for (const rg of rowGroups) {
        const members = [...rg.members].sort((a, b) => a.lane - b.lane || a.top - b.top)
        const bandLeft = Math.min(MAX_CASCADE_PCT, rg.depth * step)
        const count = members.length
        for (let i = 0; i < count; i++) {
            const item = members[i]
            if (count > 1) {
                const slot = (100 - bandLeft) / count
                item.leftPct = bandLeft + i * slot
                item.widthPct = slot
            } else {
                const hasCascadedChild = ordered.some((other) => other !== item && other._rg.depth > rg.depth
                    && other.top < item.bottom && other.bottom > item.top)
                item.leftPct = bandLeft
                item.widthPct = hasCascadedChild ? Math.max(58, 94 - bandLeft) : 100 - bandLeft
            }
            item.zIndex = 1 + rg.depth * 2 + i
        }
    }
    for (const item of ordered) delete item._rg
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
