// The behavior tree as a drawing: what each kind of node looks like, the camera over it, and the picture that is saved of it.
import { esc, tt } from './i18n.js'
import { nodeName } from './agent_text.js'

// A circle contains nodes, a rounded square does something. The sign in it says which.
const SIGNS = {
    Selector: '<path class="st-glyph" d="M -2.5 -3 A 2.5 2.5 0 1 1 1.2 -.8 C .4 -.4 0 .2 0 1 V 1.6"/><circle class="st-glyph-dot" cy="4.4" r=".9"/>',
    Sequence: '<path class="st-glyph" d="M -5.5 0 H 5.5 M 1.5 -4 L 5.5 0 L 1.5 4"/>',
    Parallel: '<path class="st-glyph" d="M -4 -4 H 5.5 M -4 0 H 5.5 M -4 4 H 5.5"/><path class="st-glyph" d="M -6.2 -5.2 V 5.2" opacity=".45"/>',
    context: '<path class="st-glyph" d="M 0 -6 L -6 -2.6 L 0 .8 L 6 -2.6 Z M -6 .9 L 0 4.3 L 6 .9"/><path class="st-glyph" d="M -6 4.2 L 0 7.2 L 6 4.2" opacity=".55"/>',
    call: '<path class="st-glyph" d="M -3.5 -4.5 L 5 0 L -3.5 4.5 Z"/>',
    wake: '<path class="st-glyph" d="M 0 -6.4 L 1.6 -1.6 L 6.4 0 L 1.6 1.6 L 0 6.4 L -1.6 1.6 L -6.4 0 L -1.6 -1.6 Z"/>',
    nothing: '<circle class="st-glyph" r="5.6"/><path class="st-glyph" d="M -3.9 -3.9 L 3.9 3.9"/>',
}
const SIZE = { root: 23, contains: 21, does: 20 }

// What a node does, as it is drawn: a call that writes to the context of a wake is one of its own.
export function signOf({ kind, action }) {
    if (kind !== 'leaf') return kind
    const writes = action?.kind === 'call' && action.path === '/Agent' && /^write_/.test(action.program || '')
    return writes ? 'context' : SIGNS[action?.kind] ? action.kind : 'nothing'
}

const shape = (contains, size) => (contains ? `<circle class="st-core" r="${size}"/>` : `<rect class="st-core" x="${-size}" y="${-size}" width="${size * 2}" height="${size * 2}" rx="10"/>`)

// The sign of a node by itself, beside its name.
export function signSvg(node, depth = 1) {
    const contains = node.kind !== 'leaf'
    return `<svg class="bt-sign" viewBox="-23 -23 46 46" aria-hidden="true"><g class="st-node is-${signOf(node)} ${contains ? 'is-comp' : 'is-leaf'}${depth ? '' : ' is-root'}">${shape(contains, 20)}<g transform="scale(1.6)">${SIGNS[signOf(node)]}</g></g></svg>`
}

const short = (text, most = 18) => (text.length <= most ? text : `${text.slice(0, most - 1)}…`)

// How many calls belong to what the node does.
function callsOf({ action }) {
    const calls = action?.kind === 'wake' ? action.before : action?.kind === 'call' && action.program === 'call_in_order' ? action.arguments?.calls : null
    return Array.isArray(calls) ? calls.length : 0
}

const round = (value) => Math.round(value * 10) / 10
// A few signs on a plate at a node, wide enough for them.
function plate(cls, attrs, x, y, { least, sign, around, height, corner = height / 2 }, text) {
    const width = Math.max(least, Math.round(text.length * sign + around))
    return `<g class="${cls}"${attrs} transform="translate(${round(x)}, ${round(y)})"><rect x="${-width / 2}" y="${-height / 2}" width="${width}" height="${height}" rx="${corner}"/>`
        + `<text y="3.2" text-anchor="middle">${esc(text)}</text></g>`
}
const CALLS = { least: 24, sign: 6.4, around: 10, height: 13, corner: 3.5 }, FOLD = { least: 19, sign: 6.8, around: 10, height: 18 }, OTHERS = { least: 52, sign: 6.8, around: 14, height: 17 }

function nodeSvg({ path, node, depth, x, y }, mode, { selected, matches, changed }) {
    const on = selected ? selected === path : !depth
    const contains = node.kind !== 'leaf', size = depth ? contains ? SIZE.contains : SIZE.does : SIZE.root
    const name = nodeName(node, depth), calls = callsOf(node)
    const above = mode === 'up' && depth > 0 && !node.nodes.length && !node.others && !node.opened
    const nameY = above ? -(size + 14) : size + (calls ? 25 : 18)
    const cls = ['st-node', `is-${signOf(node)}`, contains ? 'is-comp' : 'is-leaf', depth ? '' : 'is-root', node.faint && depth ? 'faint' : '', node.running ? 'run' : '',
        on ? 'on' : '', matches && !matches.has(path) && !on && !changed.has(path) ? 'muted' : ''].filter(Boolean).join(' ')
    const parts = [
        `<title>${esc([name, path].join(' · '))}</title>`,
        changed.has(path) ? `<circle class="st-changed" r="${size + 5}"/>` : '',
        node.folded ? `<circle class="st-fold-ring" r="${size + 4.5}"/>` : '',
        shape(contains, size),
        SIGNS[signOf(node)],
        (node.condition || []).length ? `<rect class="st-gate" x="${-size - 3.5}" y="${-size - 3.5}" width="7.5" height="7.5" rx="1.4" transform="rotate(45 ${-size} ${-size})"/>` : '',
        node.learned ? `<circle class="st-learned" cy="${-size - 5.5}" r="2.3"/>` : '',
        calls ? plate('st-calls', '', 0, size + 2, CALLS, `+${calls}`) : '',
    ]
    const button = (what, label) => ` data-bt-${what}="${esc(path)}" tabindex="0" role="button" aria-label="${esc(label)}"`
    if (node.folded) parts.push(plate('st-fold is-folded', button('fold', tt(`展开 ${node.hidden} 个子节点`, `Expand ${node.hidden} nodes`)), size + 2, -size - 2, FOLD, `${node.hidden}`))
    else if (depth && node.nodes.length) parts.push(plate('st-fold', button('fold', tt('收拢分支', 'Collapse branch')), size + 2, -size - 2, FOLD, '−'))
    if (!node.folded && (node.others || node.opened)) {
        const text = node.opened ? tt('收起底座', 'Hide core') : tt(`+${node.others} 底座`, `+${node.others} core`)
        parts.push(plate('st-others', button('others', text), 0, nameY + 17, OTHERS, text))
    }
    parts.push(`<text class="st-name" y="${nameY}" text-anchor="middle">${esc(short(name))}</text>`)
    return `<g class="${cls}" transform="translate(${x}, ${y})" data-bt-node="${esc(path)}" tabindex="0" role="button" aria-label="${esc(name)}">${parts.join('')}</g>`
}

// `selected`: the root without one; `way`: the paths from the root to it; `matches`: what a search found, null without one; `changed`: what a change of the tree was about.
export function treeSvg(shown, state) {
    const { way, matches } = state, running = new Set()
    for (const { path, node } of shown.nodes) if (node.running) for (let at = path; shown.at.has(at); at = at.slice(0, at.lastIndexOf('/'))) running.add(at)
    const lines = shown.lines.map(({ from, to, d, order, orderX, orderY }) => {
        const cls = ['st-line', running.has(to) ? 'run' : way.has(to) ? 'way' : '', shown.at.get(to).node.faint ? 'faint' : '',
            matches && !matches.has(from) && !matches.has(to) ? 'muted' : ''].filter(Boolean).join(' ')
        return `<path class="${cls}" d="${d}"/>` + (order ? `<text class="st-order" x="${orderX}" y="${orderY}" text-anchor="middle">${order}</text>` : '')
    })
    return `<svg class="st-svg" xmlns="http://www.w3.org/2000/svg" role="group" aria-label="${esc(tt('行为树', 'Behavior tree'))}"><g class="st-view">`
        + `<g>${lines.join('')}</g><g>${shown.nodes.map((one) => nodeSvg(one, shown.mode, state)).join('')}</g></g></svg>`
}

// ── the camera ──
const LEAST = .22, MOST = 3
const READABLE = .16 // from here on there is room for the names; of a tree that is only seen as a whole when it is smaller, they are left out

// The camera that shows a drawing as a whole. In a low stage it stays above the buttons at the bottom.
const LOW = 360, BUTTONS = 44
export function fitted(shown, { width, height }) {
    const low = height < LOW, free = low ? height - BUTTONS : height
    const scale = Math.min(1, (width - 48) / shown.width, (free - (low ? 24 : 64)) / shown.height)
    return { scale, x: (width - shown.width * scale) / 2, y: (free - shown.height * scale) / 2 }
}

// The camera that keeps a node where it is on the screen when the tree is placed anew.
export function kept(before, after, camera, path) {
    const was = before.at.get(path), is = after.at.get(path)
    return was && is ? { scale: camera.scale, x: camera.x + (was.x - is.x) * camera.scale, y: camera.y + (was.y - is.y) * camera.scale } : null
}

// Names of one line that would touch: the later one goes a line lower.
function apart(view, size) {
    const placed = []
    for (const text of view.querySelectorAll('.st-name')) {
        const [, x, y] = /translate\(([-\d.]+), ([-\d.]+)\)/.exec(text.closest('.st-node').getAttribute('transform')).map(Number)
        const half = [...text.textContent].reduce((width, sign) => width + (sign.charCodeAt(0) > 255 ? 1 : .56), 0) * size / 2
        let at = y + Number(text.getAttribute('y')), lower = 0
        while (placed.some((one) => Math.abs(one.x - x) < one.half + half + 4 && Math.abs(one.y - at) < size * 1.1)) { lower += size * 1.15; at += size * 1.15 }
        text.setAttribute('dy', lower.toFixed(1))
        placed.push({ x, y: at, half })
    }
}

// Moves and scales the drawing in `stage`. A tree that is seen as a whole stays so, whatever room there is for it; one that the person moved stays where it is.
export function cameraOf(stage, { onScale, onSelect, onFold, onBackground }) {
    const camera = { scale: 1, x: 0, y: 0 }
    let view = null, shown = null, sized = 0, whole = true, before = null, from = null, clicked = null
    const room = () => { const { width, height } = stage.getBoundingClientRect(); return { width: Math.max(320, width), height: Math.max(200, height) } }
    const apply = () => {
        view.setAttribute('transform', `translate(${camera.x.toFixed(1)} ${camera.y.toFixed(1)}) scale(${camera.scale.toFixed(3)})`)
        onScale(camera.scale)
        const size = Math.max(11, 11 / camera.scale) // names can be read also when the whole tree is in view
        stage.classList.toggle('is-far', camera.scale < READABLE)
        if (size === sized) return
        sized = size
        view.style.setProperty('--st-name', `${size.toFixed(2)}px`)
        apart(view, size)
    }
    const to = (next) => { Object.assign(camera, next); apply() }
    const fit = () => {
        whole = true
        before = null
        to(fitted(shown, room()))
    }
    const inView = () => {
        const { width, height } = room()
        return camera.x >= 0 && camera.y >= 0 && camera.x + shown.width * camera.scale <= width && camera.y + shown.height * camera.scale <= height
    }
    const byHand = (next) => { whole = false; before = null; to(next) }
    const zoom = (scale, at = { x: room().width / 2, y: room().height / 2 }) => {
        const next = Math.max(Math.min(LEAST, camera.scale), Math.min(MOST, scale)), ratio = next / camera.scale
        byHand({ scale: next, x: at.x - (at.x - camera.x) * ratio, y: at.y - (at.y - camera.y) * ratio })
    }
    new ResizeObserver(() => { if (shown && whole) fit() }).observe(stage)

    const over = (event, what) => event.target.closest(`[data-bt-${what}]`)
    function wire(svg) {
        svg.onpointerdown = (e) => {
            if (e.button || over(e, 'node')) return
            from = { x: e.clientX, y: e.clientY, camera: { ...camera }, moved: false }
            svg.setPointerCapture(e.pointerId)
        }
        svg.onpointermove = (e) => {
            if (!from) return
            const x = e.clientX - from.x, y = e.clientY - from.y
            from.moved ||= Math.hypot(x, y) > 3
            if (!from.moved) return
            stage.classList.add('panning')
            byHand({ x: from.camera.x + x, y: from.camera.y + y })
        }
        svg.onpointerup = svg.onpointercancel = (e) => {
            const click = from && !from.moved && e.type === 'pointerup'
            from = null
            stage.classList.remove('panning')
            if (click) onBackground()
        }
        svg.onclick = (e) => {
            if (e.detail > 1) return
            clicked = over(e, 'fold') || over(e, 'others') ? null : over(e, 'node')?.dataset.btNode
            if (clicked) onSelect(clicked)
        }
        svg.ondblclick = () => { const one = shown.at.get(clicked); if (one?.depth && (one.node.nodes.length || one.node.folded)) onFold(clicked) } // the first click may have moved it
        svg.onwheel = (e) => {
            e.preventDefault()
            const { left, top } = svg.getBoundingClientRect()
            zoom(camera.scale * (e.deltaY < 0 ? 1.14 : .88), { x: e.clientX - left, y: e.clientY - top })
        }
        svg.onkeydown = (e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return
            e.preventDefault()
            e.target.dispatchEvent(new MouseEvent('click', { bubbles: true }))
        }
    }
    return {
        fit, zoom,
        by: (ratio) => zoom(camera.scale * ratio),
        // The next drawing: the node `at` stays where it is, or else what was seen as a whole is so again and the root of any other stays.
        look(next, { at = null, anew = false } = {}) {
            const svg = stage.querySelector('.st-svg'), last = shown
            shown = next
            view = svg.querySelector('.st-view')
            sized = 0
            wire(svg)
            const stays = !anew && last && (at || !whole) ? kept(last, next, camera, at || next.nodes[0].path) : null
            if (!stays) return fit()
            to(stays)
            if (at) whole = inView()
        },
        // Brings a node into view, and `back` to what was seen before.
        show(path) {
            const one = shown.at.get(path), { width, height } = room(), edge = 60
            if (whole || !one) return
            const into = (at, most) => Math.max(edge, Math.min(most - edge, at)) - at
            const x = into(camera.x + one.x * camera.scale, width), y = into(camera.y + one.y * camera.scale, height)
            if (!x && !y) return
            before ??= { ...camera }
            to({ x: camera.x + x, y: camera.y + y })
        },
        back() { if (before) to(before); before = null },
    }
}

// ── the picture that is saved ──
const PAINT = ['fill', 'fill-opacity', 'stroke', 'stroke-opacity', 'stroke-width', 'stroke-dasharray', 'stroke-linecap', 'stroke-linejoin', 'opacity', 'filter', 'font-size', 'font-weight',
    'text-anchor', 'paint-order']

export function pictureSize({ x, y, width, height }) {
    const w = Math.ceil(width) + 48, h = Math.ceil(height) + 48
    const scale = Math.min(2, 4096 / Math.max(w, h), Math.sqrt(8e6 / (w * h)))
    return { x: x - 24, y: y - 24, width: w, height: h, scale }
}

// The whole drawing as it is now, folded or marked, whatever part of it is in view.
export function picture(svg, background) {
    const { x, y, width, height, scale } = pictureSize(svg.querySelector('.st-view').getBBox())
    const copy = svg.cloneNode(true), drawn = svg.querySelectorAll('*')
    copy.querySelectorAll('*').forEach((node, number) => {
        const style = getComputedStyle(drawn[number])
        for (const name of PAINT) node.style.setProperty(name, style.getPropertyValue(name))
        if (node.localName === 'text') node.style.fontFamily = 'system-ui, sans-serif'
        for (const { name } of [...node.attributes]) if (name.startsWith('data-') || name === 'tabindex' || name === 'role') node.removeAttribute(name)
    })
    copy.firstElementChild.removeAttribute('transform')
    const ground = svg.ownerDocument.createElementNS(svg.namespaceURI, 'rect')
    for (const [name, value] of Object.entries({ x, y, width, height, fill: background })) ground.setAttribute(name, value)
    copy.prepend(ground)
    for (const [name, value] of Object.entries({ viewBox: `${x} ${y} ${width} ${height}`, width, height })) copy.setAttribute(name, value)
    return { blob: new Blob([new XMLSerializer().serializeToString(copy)], { type: 'image/svg+xml;charset=utf-8' }), width: Math.floor(width * scale), height: Math.floor(height * scale) }
}

export async function asPng({ blob, width, height }) {
    const url = URL.createObjectURL(blob)
    try {
        const image = new Image()
        image.src = url
        await image.decode()
        const canvas = Object.assign(document.createElement('canvas'), { width, height })
        canvas.getContext('2d').drawImage(image, 0, 0, width, height)
        return await new Promise((done, failed) => canvas.toBlob((png) => (png ? done(png) : failed(new Error('no picture'))), 'image/png'))
    } finally { URL.revokeObjectURL(url) }
}
