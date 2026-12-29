// Where each node of the behavior tree is on the canvas. A node here is one of `nested` (agent_text.js): its path is
// `node`, those it contains are `nodes`. `project` leaves out what is folded, `layout` places the rest.
export const LAYOUTS = ['radial', 'up', 'down', 'right']

const round = (value) => Math.round(value * 10) / 10
const contained = (node) => node.nodes || []

export function each(root, visit, depth = 0) {
    if (!root) return
    visit(root, depth)
    for (const node of contained(root)) each(node, visit, depth + 1)
}

export function find(root, path) {
    let found = null
    each(root, (node) => { if (node.node === path) found = node })
    return found
}

// The path of a node and of all that contain it.
export function wayTo(root, path) {
    const way = new Set()
    const go = (node) => {
        const on = node.node === path || contained(node).some(go)
        if (on) way.add(node.node)
        return on
    }
    if (root && path) go(root)
    return way
}

export const hasLearned = (node) => !!node.learned || contained(node).some(hasLearned)
const goesOn = (node) => !!node.running || contained(node).some(goesOn)
const size = (node) => together(contained(node))
const together = (nodes) => nodes.reduce((sum, one) => sum + 1 + size(one), 0)
const learnedOnly = (root, focus) => focus === 'learned' && hasLearned(root)
const keptIn = (node, depth, only) => (only && depth >= 1 ? contained(node).filter(hasLearned) : contained(node))

// What is folded at first: nothing while the whole tree is small, else what is below the second level.
export function foldedAtFirst(root, { focus = 'all', budget = 18 } = {}) {
    const folded = new Set()
    if (!root) return folded
    const only = learnedOnly(root, focus)
    const count = (node, depth) => keptIn(node, depth, only).reduce((sum, one) => sum + count(one, depth + 1), 1)
    if (count(root, 0) <= budget) return folded
    const fold = (node, depth, beside) => {
        const inside = keptIn(node, depth, only)
        if (!inside.length) return
        if (depth < 2) {
            for (const one of inside) fold(one, depth + 1, inside.length)
        } else if (depth === 2 && beside === 1 && inside.length <= 4) {
            for (const one of inside) if (keptIn(one, depth + 1, only).length) folded.add(one.node)
        } else folded.add(node.node)
    }
    fold(root, 0, 1)
    return folded
}

// The tree as it is shown. Each node has `hidden`, how many are folded in it, `others`, how many that the tree began with are left out of it, and `running` also if one of these is.
// `found` are the paths that a search has to show, whatever is folded.
export function project(root, { focus = 'all', folded = new Set(), opened = new Set(), found = new Set() } = {}) {
    if (!root) return null
    const only = learnedOnly(root, focus), shown = new Set()
    for (const path of found) for (const one of wayTo(root, path)) shown.add(one)
    const go = (node, depth) => {
        const all = contained(node)
        const here = only && depth >= 1 && !opened.has(node.node) ? all.filter((one) => hasLearned(one) || shown.has(one.node)) : all
        const isFolded = here.length > 0 && folded.has(node.node) && !here.some((one) => shown.has(one.node))
        const hidden = isFolded ? here : [], others = all.filter((one) => !here.includes(one))
        return {
            ...node,
            nodes: isFolded ? [] : here.map((one) => go(one, depth + 1)),
            folded: isFolded,
            hidden: together(hidden),
            running: !!node.running || [...hidden, ...others].some(goesOn),
            others: together(others),
            opened: only && depth >= 1 && opened.has(node.node) && all.some((one) => !hasLearned(one)),
            faint: only && !node.learned,
        }
    }
    return go(root, 0)
}

// ── placing ──
// Around the root: every ring is one step further out, and the step is what the widest ring needs. A node has the share
// of the circle that the nodes it contains need, so no two names touch and no two lines cross.
const NODE_W = 116, NODE_H = 84, RING = 162
const MIDDLING = Math.sqrt((NODE_W ** 2 + NODE_H ** 2) / 2)
const widthAt = (angle) => (angle == null ? MIDDLING : Math.hypot(NODE_W * Math.sin(angle), NODE_H * Math.cos(angle)))

function radial(root) {
    let angles = new Map(), ring = RING
    for (let pass = 0; pass < 3; pass++) { // how wide a node is depends on its angle, and this on how wide the others are
        const share = new Map(), next = new Map()
        const measure = (node, depth) => {
            const inside = contained(node).reduce((sum, one) => sum + measure(one, depth + 1), 0)
            const own = depth ? Math.max(widthAt(angles.get(node)) / depth, inside) : inside
            share.set(node, own)
            return own
        }
        ring = Math.max(RING, measure(root, 0) / (2 * Math.PI))
        const turn = (node, from, to, depth) => {
            const inside = contained(node)
            if (!inside.length) return next.set(node, (from + to) / 2)
            const all = Math.max(1e-6, inside.reduce((sum, one) => sum + share.get(one), 0))
            let at = from
            for (const one of inside) {
                const span = (to - from) * share.get(one) / all
                turn(one, at, at + span, depth + 1)
                at += span
            }
            const middle = (next.get(inside[0]) + next.get(inside.at(-1))) / 2
            const margin = depth ? Math.min((to - from) * .45, widthAt(pass ? (from + to) / 2 : null) / (2 * depth * ring)) : 0
            next.set(node, depth ? Math.max(from + margin, Math.min(to - margin, middle)) : (from + to) / 2)
        }
        turn(root, -Math.PI / 2, Math.PI * 1.5, 0)
        angles = next
    }
    const placed = []
    each(root, (node, depth) => placed.push({ node, depth, x: depth * ring * Math.cos(angles.get(node)), y: depth * ring * Math.sin(angles.get(node)) }))
    return placed
}

// In one direction: `u` goes along a level, `v` away from the root. What a node contains is packed by its outline, so a
// short branch moves under the crown of a tall one, and many nodes in one get two or three rows.
const BAND = 34

class Outline {
    constructor(items, lines, half) {
        this.items = items
        this.lines = lines
        this.left = new Map()
        this.right = new Map()
        for (const { u, v } of items) this.stamp(u, v, half, 2)
        for (const [from, to] of lines) {
            for (const at of [.35, .65]) this.stamp(from.u + (to.u - from.u) * at, from.v + (to.v - from.v) * at, 20, 1)
        }
        this.from = Math.min(...items.map(({ u }) => u)) - half
        this.to = Math.max(...items.map(({ u }) => u)) + half
        this.height = Math.max(...items.map(({ v }) => v))
    }

    stamp(u, v, half, around) {
        const at = Math.round(v / BAND)
        for (let band = at - around; band <= at + around; band++) {
            this.left.set(band, Math.min(this.left.get(band) ?? Infinity, u - half))
            this.right.set(band, Math.max(this.right.get(band) ?? -Infinity, u + half))
        }
    }

    shift(du, dv) {
        for (const item of this.items) { item.u += du; item.v += dv }
    }
}

// Where each outline of a row goes, the row centered on 0.
function pack(row, gap, apart) {
    const right = new Map(), at = []
    let from = Infinity, to = -Infinity
    row.forEach((one, number) => {
        let u = 0
        if (number) {
            const needs = [...one.left].filter(([band]) => right.has(band)).map(([band, left]) => right.get(band) - left + gap)
            u = needs.length ? Math.max(...needs) : at.at(-1) + apart + gap
        }
        for (const [band, edge] of one.right) right.set(band, Math.max(right.get(band) ?? -Infinity, edge + u))
        at.push(u)
        from = Math.min(from, one.from + u)
        to = Math.max(to, one.to + u)
    })
    return at.map((u) => u - (from + to) / 2)
}

function directed(root, mode) {
    const sideways = mode === 'right'
    const apart = sideways ? 90 : 118, level = sideways ? 168 : 126, nextRow = sideways ? 132 : 96, half = apart / 2
    const grow = (node, depth) => {
        const self = { node, depth, u: 0, v: 0 }, inside = contained(node).map((one) => grow(one, depth + 1))
        if (inside.length >= 6) {
            const count = inside.length >= 14 ? 3 : 2
            const left = node.kind === 'Parallel' ? [...inside].sort((a, b) => a.height - b.height) : [...inside]
            for (let row = 0, v = level; row < count; row++) {
                const these = left.splice(0, Math.ceil(left.length / (count - row)))
                const at = pack(these, 4, apart), shifted = row % 2 ? Math.round(apart * .42) : 0
                v += these.reduce((most, one, number) => { const { height } = one; one.shift(at[number] + shifted, v); return Math.max(most, height) }, 0) + nextRow
            }
        } else if (inside.length) {
            const at = pack(inside, 6, apart), middle = (at[0] + at.at(-1)) / 2 // the stems of the first and the last are as long
            inside.forEach((one, number) => one.shift(at[number] - middle, level))
        }
        return new Outline([self, ...inside.flatMap((one) => one.items)], [...inside.flatMap((one) => [...one.lines, [self, one.items[0]]])], half)
    }
    const away = mode === 'down' ? 1 : -1
    return grow(root, 0).items.map(({ node, depth, u, v }) => ({ node, depth, x: sideways ? v : u, y: sideways ? u : away * v }))
}

function line(from, to, mode) {
    const between = (a, b, at) => round(a + (b - a) * at)
    if (mode === 'up' || mode === 'down') { const y = between(from.y, to.y, .5); return `M ${from.x} ${from.y} C ${from.x} ${y}, ${to.x} ${y}, ${to.x} ${to.y}` }
    if (mode === 'right') { const x = between(from.x, to.x, .5); return `M ${from.x} ${from.y} C ${x} ${from.y}, ${x} ${to.y}, ${to.x} ${to.y}` }
    return `M ${from.x} ${from.y} C ${between(from.x, to.x, .35)} ${between(from.y, to.y, .35)}, ${between(from.x, to.x, .65)} ${between(from.y, to.y, .65)}, ${to.x} ${to.y}`
}

// {mode, width, height, nodes: [{path, node, depth, x, y}], lines: [{from, to, d, order, orderX, orderY}], at: path → node}
export function layout(root, mode = 'radial') {
    if (!root) return { mode, width: 960, height: 540, nodes: [], lines: [], at: new Map() }
    const placed = mode === 'radial' ? radial(root) : directed(root, mode)
    const xs = placed.map(({ x }) => x), ys = placed.map(({ y }) => y)
    const left = Math.min(...xs) - 110, top = Math.min(...ys) - 96
    const nodes = placed.map(({ node, depth, x, y }) => ({ path: node.node, node, depth, x: round(x - left), y: round(y - top) }))
    const at = new Map(nodes.map((one) => [one.path, one]))
    const lines = nodes.flatMap((from) => contained(from.node).map((one, number, all) => {
        const to = at.get(one.node), ordered = from.node.kind !== 'Parallel' && all.length > 1
        return {
            from: from.path, to: to.path, d: line(from, to, mode), order: ordered ? number + 1 : null,
            orderX: round(from.x + (to.x - from.x) * .34), orderY: round(from.y + (to.y - from.y) * .34 - 7),
        }
    }))
    return { mode, width: Math.max(720, Math.round(Math.max(...xs) - left + 110)), height: Math.max(440, Math.round(Math.max(...ys) - top + 96)), nodes, lines, at }
}
