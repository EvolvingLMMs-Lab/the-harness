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

const pill = (cls, attrs, x, y, width, height, text) => `<g class="${cls}" ${attrs} transform="translate(${round(x)}, ${round(y)})">`
    + `<rect x="${-width / 2}" y="${-height / 2}" width="${width}" height="${height}" rx="${height / 2}"/><text y="3.2" text-anchor="middle">${esc(text)}</text></g>`
const round = (value) => Math.round(value * 10) / 10

function nodeSvg({ path, node, depth, x, y }, mode, { selected, way, matches, changed }) {
    const contains = node.kind !== 'leaf', size = depth ? contains ? SIZE.contains : SIZE.does : SIZE.root
    const name = nodeName(node, depth), calls = callsOf(node)
    const above = mode === 'up' && depth > 0 && !node.nodes.length && !node.others && !node.opened
    const nameY = above ? -(size + 14) : size + (calls ? 25 : 18)
    const cls = ['st-node', `is-${signOf(node)}`, contains ? 'is-comp' : 'is-leaf', depth ? '' : 'is-root', node.faint && depth ? 'faint' : '', node.running ? 'run' : '',
        selected === path ? 'on' : '', matches && !matches.has(path) && selected !== path && !changed.has(path) ? 'muted' : ''].filter(Boolean).join(' ')
    const parts = [
        `<title>${esc([name, path, node.triggers ? tt(`触发 ${node.triggers} 次`, `${node.triggers} triggers`) : ''].filter(Boolean).join(' · '))}</title>`,
        changed.has(path) ? `<circle class="st-changed" r="${size + 5}"/>` : '',
        node.folded ? `<circle class="st-fold-ring" r="${size + 4.5}"/>` : '',
        shape(contains, size),
        SIGNS[signOf(node)],
        (node.condition || []).length ? `<rect class="st-gate" x="${-size - 3.5}" y="${-size - 3.5}" width="7.5" height="7.5" rx="1.4" transform="rotate(45 ${-size} ${-size})"/>` : '',
        node.learned ? `<circle class="st-learned" cy="${-size - 5.5}" r="2.3"/>` : '',
        calls ? pill('st-calls', '', 0, size + 2, Math.max(24, Math.round(`+${calls}`.length * 6.4 + 10)), 13, `+${calls}`) : '',
    ]
    const button = (what, label) => `data-bt-${what}="${esc(path)}" role="button" aria-label="${esc(label)}"`
    if (node.folded) parts.push(pill('st-fold is-folded', button('fold', tt(`展开 ${node.hidden} 个子节点`, `Expand ${node.hidden} nodes`)), size + 2, -size - 2, Math.max(19, Math.round(`${node.hidden}`.length * 6.8 + 10)), 18, `${node.hidden}`))
    else if (depth && node.nodes.length) parts.push(pill('st-fold', button('fold', tt('收拢分支', 'Collapse branch')), size + 2, -size - 2, 18, 18, '−'))
    if (!node.folded && (node.others || node.opened)) {
        const text = node.opened ? tt('收起底座', 'Hide core') : tt(`+${node.others} 底座`, `+${node.others} core`)
        parts.push(pill('st-others', button('others', text), 0, nameY + 17, Math.max(52, Math.round(text.length * 6.8 + 14)), 17, text))
    }
    parts.push(`<text class="st-name" y="${nameY}" text-anchor="middle">${esc(short(name))}</text>`)
    return `<g class="${cls}" transform="translate(${x}, ${y})" data-bt-node="${esc(path)}" tabindex="0" role="button" aria-label="${esc(name)}"${way.has(path) ? ' data-way' : ''}>${parts.join('')}</g>`
}

// `way`: the paths from the root to the selected node; `matches`: what a search found, null without one; `changed`: what a change of the tree was about.
export function treeSvg(shown, state) {
    const { way, matches } = state, running = new Set()
    for (const { path, node } of shown.nodes) if (node.running) for (let at = path; shown.at.has(at); at = at.slice(0, at.lastIndexOf('/'))) running.add(at)
    const lines = shown.lines.map(({ from, to, d, order, orderX, orderY }) => {
        const cls = ['st-line', running.has(to) ? 'run' : way.has(from) && way.has(to) ? 'way' : '', shown.at.get(to).node.faint ? 'faint' : '',
            matches && !matches.has(from) && !matches.has(to) ? 'muted' : ''].filter(Boolean).join(' ')
        return `<path class="${cls}" d="${d}"/>` + (order ? `<text class="st-order" x="${orderX}" y="${orderY}" text-anchor="middle">${order}</text>` : '')
    })
    return `<svg class="st-svg" xmlns="http://www.w3.org/2000/svg" role="group" aria-label="${esc(tt('行为树', 'Behavior tree'))}"><g data-bt-view>`
        + `<g>${lines.join('')}</g><g>${shown.nodes.map((one) => nodeSvg(one, shown.mode, state)).join('')}</g></g></svg>`
}

// ── the camera ──
const LEAST = .22, MOST = 3
const within = (scale) => Math.max(LEAST, Math.min(MOST, scale))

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

// Moves and scales the drawing in `stage`. The camera stays the same while drawings change: `look` takes the next one.
export function cameraOf(stage, { onScale, onSelect, onFold, onBackground }) {
    const camera = { scale: 1, x: 0, y: 0 }
    let view = null, shown = null, sized = 0
    const room = () => { const { width, height } = stage.getBoundingClientRect(); return { width: Math.max(320, width), height: Math.max(260, height) } }
    const apply = () => {
        view.setAttribute('transform', `translate(${camera.x.toFixed(1)} ${camera.y.toFixed(1)}) scale(${camera.scale.toFixed(3)})`)
        onScale(camera.scale)
        const size = Math.max(11, 11 / camera.scale) // names can be read also when the whole tree is in view
        if (size === sized) return
        sized = size
        view.style.setProperty('--st-name', `${size.toFixed(2)}px`)
        apart(view, size)
    }
    const fit = () => {
        const { width, height } = room()
        camera.scale = Math.max(LEAST, Math.min(1, (width - 48) / shown.width, (height - 64) / shown.height))
        camera.x = (width - shown.width * camera.scale) / 2
        camera.y = (height - shown.height * camera.scale) / 2
        apply()
    }
    const zoom = (scale, at = { x: room().width / 2, y: room().height / 2 }) => {
        const next = within(scale), ratio = next / camera.scale
        Object.assign(camera, { scale: next, x: at.x - (at.x - camera.x) * ratio, y: at.y - (at.y - camera.y) * ratio })
        apply()
    }
    let from = null
    const over = (event, what) => event.target.closest?.(`[data-bt-${what}]`)
    function wire(svg) {
        svg.onpointerdown = (e) => {
            if (e.button || over(e, 'node')) return
            from = { x: e.clientX - camera.x, y: e.clientY - camera.y, moved: false, startX: e.clientX, startY: e.clientY }
            stage.classList.add('panning')
            svg.setPointerCapture(e.pointerId)
        }
        svg.onpointermove = (e) => {
            if (!from) return
            from.moved ||= Math.hypot(e.clientX - from.startX, e.clientY - from.startY) > 3
            camera.x = e.clientX - from.x
            camera.y = e.clientY - from.y
            apply()
        }
        svg.onpointerup = svg.onpointercancel = (e) => {
            const click = from && !from.moved && e.type === 'pointerup'
            from = null
            stage.classList.remove('panning')
            if (click) onBackground()
        }
        svg.onclick = (e) => { const node = !over(e, 'fold') && !over(e, 'others') && over(e, 'node'); if (node && e.detail < 2) onSelect(node.dataset.btNode) }
        svg.ondblclick = (e) => { const path = over(e, 'node')?.dataset.btNode, one = shown.at.get(path); if (one?.depth && (one.node.nodes.length || one.node.folded)) onFold(path) }
        svg.onwheel = (e) => {
            e.preventDefault()
            const { left, top } = svg.getBoundingClientRect()
            zoom(camera.scale * (e.deltaY < 0 ? 1.14 : .88), { x: e.clientX - left, y: e.clientY - top })
        }
        svg.onkeydown = (e) => {
            const node = over(e, 'node')
            if (!node || (e.key !== 'Enter' && e.key !== ' ')) return
            e.preventDefault()
            onSelect(node.dataset.btNode)
        }
    }
    return {
        camera, fit, zoom,
        // The next drawing: seen as the last one was, with a node `at` the same place, or as a whole.
        look(next, { at = null, whole = false } = {}) {
            const svg = stage.querySelector('.st-svg'), before = shown
            shown = next
            view = svg.querySelector('[data-bt-view]')
            sized = 0
            wire(svg)
            const same = before && before.mode === next.mode && Math.abs(before.width - next.width) < 40 && Math.abs(before.height - next.height) < 40
            const stays = whole || !before ? null : (at && kept(before, next, camera, at)) || (same ? camera : null)
            if (!stays) return fit()
            Object.assign(camera, stays)
            apply()
        },
    }
}

// ── the picture that is saved ──
const PAINT = ['fill', 'fill-opacity', 'stroke', 'stroke-opacity', 'stroke-width', 'stroke-dasharray', 'stroke-linecap', 'stroke-linejoin', 'opacity', 'font-size', 'font-weight', 'letter-spacing',
    'text-anchor', 'paint-order']

export function pictureSize({ x, y, width, height }) {
    const w = Math.ceil(width) + 48, h = Math.ceil(height) + 48
    const scale = Math.min(2, 4096 / Math.max(w, h), Math.sqrt(8e6 / (w * h)))
    return { x: x - 24, y: y - 24, width: w, height: h, scale }
}

// The whole drawing as it is now, folded or marked, whatever part of it is in view.
export function picture(svg, background) {
    const { x, y, width, height, scale } = pictureSize(svg.querySelector('[data-bt-view]').getBBox())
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
