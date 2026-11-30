// Time-grid layout in pixels, including the space short entries need to be legible.
export const laneCapacity = (width, view) => Math.max(1, Math.min(view === 'week' ? 2 : 4, Math.floor(width / 72)))
const byPosition = (a, b) => a.top - b.top || b.bottom - a.bottom

function lanes(items) {
    const positioned = []
    let cluster = [], ends = [], last = -Infinity
    const flush = () => {
        for (const item of cluster) positioned.push({ ...item, of: ends.length })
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

export function layoutTimed(items, capacity, hour, dayBottom) {
    // Long entries stay on the time axis without gluing successive bursts together.
    const long = [], short = []
    for (const item of items) (item.bottom - item.top >= 2 * hour ? long : short).push(item)
    const visible = [...long]
    let burst = [], bottom = -Infinity
    const flush = () => {
        if (!burst.length) return
        const [first] = burst
        const neighbors = long.filter((item) => item.top < bottom && item.bottom > first.top)
        const together = lanes([...burst, ...neighbors]).reduce((max, item) => Math.max(max, item.of), 0)
        const dots = burst.filter((item) => item.dot)
        const crowdedDots = dots.some((item, i) => i > 0 && dots[i - 1].bottom > item.top)
        if (burst.length < 2 || (!crowdedDots && together <= capacity)) visible.push(...burst)
        else {
            const ranked = [...burst].sort((a, b) => a.priority - b.priority || byPosition(a, b))
            const reserved = Math.min(capacity - 1, lanes(neighbors).reduce((max, item) => Math.max(max, item.of), 0))
            // Keep important entries directly actionable where there is space, but never make a one-entry group.
            const keep = Math.min(capacity - reserved - 1, ranked.filter((item) => item.priority < 2).length, ranked.length - 2)
            const hidden = ranked.slice(keep).sort(byPosition)
            const top = Math.min(hidden[0].top, Math.max(0, dayBottom - 24))
            visible.push(...ranked.slice(0, keep), { top,
                bottom: Math.min(dayBottom, Math.max(top + 24, ...hidden.map((item) => item.bottom))),
                group: hidden.map((item) => item.entry) })
        }
        burst = []; bottom = -Infinity
    }
    for (const item of short.sort(byPosition)) {
        if (item.top >= bottom || (burst.length && item.top >= burst[0].top + hour)) flush()
        burst.push(item)
        bottom = Math.max(bottom, item.bottom)
    }
    flush()
    return lanes(visible)
}
