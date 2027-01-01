// A screenshot, a region of it, and marks on it (Alt+A, ⌃⌘A on macOS, or the scissors in the composer).
// In the desktop app the shell takes the picture (shell/src-tauri/src/capture.rs): on Windows it
// lays it over each screen, where capture_window.js opens this editor on it, on macOS the
// system's picker takes the region. In a browser the screen is asked for here.
// The picture stays on this computer until the owner copies it or puts it in a message.
import { language, tt } from './i18n.js'
import { el, toast, isImeComposing } from './ui.js'
import { icon } from './icons.js'
import { combo, mac } from './keys.js'

const COLORS = ['#f04747', '#f5b83d', '#3ba55d', '#3d8bf5', '#ffffff', '#111111']
const TOOLS = [['rect', 'square', '矩形', 'Rectangle'], ['arrow', 'arrow', '箭头', 'Arrow'], ['pen', 'edit', '画笔', 'Pen'],
    ['text', 'text', '文字', 'Text'], ['mosaic', 'mosaic', '马赛克', 'Mosaic']]
const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w']
const shell = () => window.__TAURI_INTERNALS__ || null
let open = null

// ── taking it ──

// `insert(file)`: puts the picture in the message being written; absent where there is none.
export async function capture({ insert, hideMain = false } = {}) {
    if (open) return
    if (shell()) {
        waiting = insert || null
        try {
            const bytes = await shell().invoke('capture_start', {
                insert: !!insert,
                language: language(),
                theme: document.documentElement.dataset.theme || '',
                hideMain: !!hideMain,
            })
            // macOS: the region its own picker took, to mark. Elsewhere it goes on over the screens.
            if (bytes.byteLength) {
                waiting = null
                here(await decode(bytes), insert, true)
            }
            return
        } catch (e) {
            waiting = null
            if (e === 'permission') return toast(tt('没有录屏权限', 'Screen recording is not allowed'), { error: true,
                fix: tt('系统设置 › 隐私与安全性 › 录屏', 'System Settings › Privacy & Security › Screen Recording') })
            if (e === 'failed') return toast(tt('无法截图', 'Unable to capture the screen'), { error: true })
            // A shell without it (Linux, or one older than this page): the page's own way.
        }
    }
    open = true
    let picture
    try { picture = await shot() } catch (e) {
        open = null
        if (e?.name !== 'NotAllowedError' && e?.name !== 'AbortError') toast(tt('无法截图', 'Unable to capture the screen'), { error: true })
        return
    }
    here(picture, insert)
}

function here(picture, insert, whole) {
    open = true
    edit(picture, { whole, insert: insert && (blob => insert(file(blob))), onClose: () => { open = null } })
}

async function decode(bytes) {
    const image = await createImageBitmap(new Blob([bytes], { type: 'image/png' })), canvas = document.createElement('canvas')
    canvas.width = image.width; canvas.height = image.height
    canvas.getContext('2d').drawImage(image, 0, 0)
    return canvas
}

const file = blob => new File([blob], tt('截图', 'screenshot') + '.png', { type: 'image/png' })

// The shell's side: its shortcut works while another program is in front, and a picture
// finished over the screen comes back to the message it was started from.
let waiting = null
// `refused()`: another program has the shortcut, so it never reaches this one.
export function connect(take, refused) {
    if (!shell()) return
    window.__harnessCapture = take
    window.__harnessCaptured = async () => {
        const insert = waiting
        waiting = null
        const bytes = await shell().invoke('capture_take')
        if (insert && bytes.byteLength) insert(file(new Blob([bytes], { type: 'image/png' })))
    }
    shell().invoke('capture_shortcut').catch(e => { if (e !== 'unsupported') refused() })
}

async function shot() {
    const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false })
    try {
        const video = document.createElement('video')
        video.srcObject = stream
        video.muted = true
        await video.play()
        await new Promise(resolve => video.requestVideoFrameCallback ? video.requestVideoFrameCallback(resolve) : setTimeout(resolve, 200))
        const canvas = document.createElement('canvas')
        canvas.width = video.videoWidth
        canvas.height = video.videoHeight
        canvas.getContext('2d').drawImage(video, 0, 0)
        return canvas
    } finally { stream.getTracks().forEach(track => track.stop()) }
}

// ── the part of the picture ──

// The part of `r` = {x, y, w, h} inside the picture, whichever corner it was drawn from; whole pixels.
export function region(r, width, height) {
    const left = Math.max(0, Math.round(Math.min(r.x, r.x + r.w))), top = Math.max(0, Math.round(Math.min(r.y, r.y + r.h)))
    const right = Math.min(width, Math.round(Math.max(r.x, r.x + r.w))), bottom = Math.min(height, Math.round(Math.max(r.y, r.y + r.h)))
    return right - left < 4 || bottom - top < 4 ? null : { x: left, y: top, w: right - left, h: bottom - top }
}

// `area` with the edges its `handle` holds moved by dx, dy; past the opposite edge it turns over.
export function resized(area, handle, dx, dy, width, height) {
    let { x, y, w, h } = area
    if (handle.includes('w')) { x += dx; w -= dx }
    if (handle.includes('e')) w += dx
    if (handle.includes('n')) { y += dy; h -= dy }
    if (handle.includes('s')) h += dy
    return region({ x, y, w, h }, width, height) || area
}

// `area` moved by dx, dy, whole and inside the picture.
export function moved(area, dx, dy, width, height) {
    return { ...area, x: Math.round(Math.min(Math.max(0, area.x + dx), width - area.w)), y: Math.round(Math.min(Math.max(0, area.y + dy), height - area.h)) }
}

// What a click takes: the window at the point (`windows`: the front one first), else the whole screen.
export function under(point, windows, width, height) {
    for (const [x, y, w, h] of windows) {
        if (point.x >= x && point.y >= y && point.x < x + w && point.y < y + h) {
            const found = region({ x, y, w, h }, width, height)
            if (found) return found
        }
    }
    return { x: 0, y: 0, w: width, h: height }
}

// Pure undo/redo/clear history stack for canvas annotations (`clear()` is undoable via Ctrl+Z).
export function createMarkHistory() {
    let current = []
    let done = []
    let undone = []
    return {
        get marks() { return current },
        get canUndo() { return done.length > 0 },
        get canRedo() { return undone.length > 0 },
        get canClear() { return current.length > 0 },
        push(mark) {
            current = [...current, mark]
            done.push({ kind: 'push', mark })
            undone = []
            return current
        },
        undo() {
            if (!done.length) return false
            const op = done.pop()
            if (op.kind === 'push') current = current.slice(0, -1)
            else if (op.kind === 'clear') current = op.prev.slice()
            undone.push(op)
            return true
        },
        redo() {
            if (!undone.length) return false
            const op = undone.pop()
            if (op.kind === 'push') current = [...current, op.mark]
            else if (op.kind === 'clear') current = []
            done.push(op)
            return true
        },
        clear() {
            if (!current.length) return false
            done.push({ kind: 'clear', prev: current })
            current = []
            undone = []
            return true
        },
        reset() {
            current = []
            done = []
            undone = []
        },
    }
}

// Resolve where a finished screenshot inserts: active Talk thread, active Workspace composer, or copy-only.
export function resolveCaptureTarget({ page, focused = true, hidden = false, hasTalkThread = false, canWorkAttach = false } = {}) {
    if (!focused || hidden) return 'copy-only'
    if (page === 'messages' && hasTalkThread) return 'talk'
    if (page === 'work' && canWorkAttach) return 'work'
    return 'copy-only'
}

// Clamp the floating text annotation input so it never clips outside the viewport edges.
export function clampTextInputPos(x, y, vw, vh, { width = 156, height = 36, pad = 8 } = {}) {
    const maxX = Math.max(pad, (Number(vw) || 0) - width - pad)
    const maxY = Math.max(pad, (Number(vh) || 0) - height - pad)
    return {
        x: Math.round(Math.min(Math.max(pad, Number(x) || 0), maxX)),
        y: Math.round(Math.min(Math.max(pad, Number(y) || 0), maxY)),
    }
}

function drawMark(ctx, mark, picture) {
    const { tool, color, points, scale } = mark, [a] = points, b = points[points.length - 1]
    ctx.save()
    Object.assign(ctx, { strokeStyle: color, fillStyle: color, lineWidth: 3 * scale, lineCap: 'round', lineJoin: 'round' })
    if (tool === 'rect') ctx.strokeRect(a.x, a.y, b.x - a.x, b.y - a.y)
    else if (tool === 'arrow') {
        const angle = Math.atan2(b.y - a.y, b.x - a.x), head = 14 * scale
        ctx.beginPath()
        ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y)
        for (const side of [-1, 1]) { ctx.moveTo(b.x, b.y); ctx.lineTo(b.x - head * Math.cos(angle + side * .5), b.y - head * Math.sin(angle + side * .5)) }
        ctx.stroke()
    } else if (tool === 'pen') {
        ctx.beginPath()
        points.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y))
        ctx.stroke()
    } else if (tool === 'text') {
        ctx.font = `600 ${20 * scale}px system-ui, sans-serif`
        ctx.textBaseline = 'top'
        ctx.fillText(mark.text, a.x, a.y)
    } else if (tool === 'mosaic') {
        const r = region({ x: a.x, y: a.y, w: b.x - a.x, h: b.y - a.y }, picture.width, picture.height)
        if (r) {
            const cell = Math.max(6, Math.round(12 * scale)), small = document.createElement('canvas')
            small.width = Math.max(1, Math.ceil(r.w / cell)); small.height = Math.max(1, Math.ceil(r.h / cell))
            small.getContext('2d').drawImage(picture, r.x, r.y, r.w, r.h, 0, 0, small.width, small.height)
            ctx.imageSmoothingEnabled = false
            ctx.drawImage(small, r.x, r.y, r.w, r.h)
        }
    }
    ctx.restore()
}

// ── the editor ──

// Over the whole window: a click takes the window under the pointer or the whole screen, a drag
// takes a region; the region is then moved, resized and marked where it is.
// `picture`: a canvas; `over`: the window lies over the screen it is of; `windows`: [[x, y, w, h]] on it, the front one first; `insert(blob)`: absent
// where there is no message to put it in; `whole`: all of it is the region already; `onSelect`: a region was begun; `onClose`: it is over.
export function edit(picture, { windows = [], over, whole, insert, onSelect, onClose } = {}) {
    const name = tt('截图', 'Screenshot'), returnTo = document.activeElement
    const { width, height } = picture
    const layer = el('div', 'cap', `<div class="cap-view"><canvas class="cap-marks" width="${width}" height="${height}"></canvas>
          <div class="cap-area">${HANDLES.map(h => `<i data-handle="${h}"></i>`).join('')}<output></output></div></div>
        <div class="cap-bar" role="toolbar" aria-label="${name}" hidden>
          ${TOOLS.map(([id, glyph, zh, en]) => `<button type="button" data-tool="${id}" aria-pressed="false" aria-label="${tt(zh, en)}" data-tip="${tt(zh, en)}">${icon(glyph)}</button>`).join('')}
          <span class="cap-colors">${COLORS.map(c => `<button type="button" data-color="${c}" aria-label="${c}" style="--c:${c}"></button>`).join('')}</span>
          <button type="button" data-do="undo" aria-label="${tt('撤销', 'Undo')}" data-tip="${tt('撤销', 'Undo')}" data-keys="${mac ? '⌘Z' : 'Ctrl+Z'}">${icon('rewind')}</button>
          <button type="button" data-do="redo" aria-label="${tt('重做', 'Redo')}" data-tip="${tt('重做', 'Redo')}" data-keys="${mac ? '⇧⌘Z' : 'Ctrl+Y'}">${icon('forward')}</button>
          <button type="button" data-do="clear" aria-label="${tt('清空', 'Clear')}" data-tip="${tt('清空标注', 'Clear annotations')}">${icon('clear')}</button>
          <span class="cap-gap"></span>
          <button type="button" class="btn quiet" data-do="cancel">${tt('取消', 'Cancel')}</button>
          <button type="button" class="btn${insert ? ' quiet' : ''}" data-do="copy">${tt('复制', 'Copy')}</button>
          ${insert ? `<button type="button" class="btn" data-do="insert">${tt('插入', 'Insert')}</button>` : ''}
        </div>`)
    layer.setAttribute('role', 'dialog')
    layer.setAttribute('aria-modal', 'true')
    layer.setAttribute('aria-label', name)
    layer.dataset.modalOverlay = ''
    layer.tabIndex = -1
    layer.classList.toggle('over', !!over)
    const view = layer.querySelector('.cap-view'), frame = layer.querySelector('.cap-area'), size = frame.querySelector('output')
    const bar = layer.querySelector('.cap-bar'), ctx = layer.querySelector('.cap-marks').getContext('2d')
    picture.classList.add('cap-picture')
    view.prepend(picture)
    document.body.append(layer)
    layer.focus()

    let area = whole ? { x: 0, y: 0, w: width, h: height } : null, hover = under({ x: -1, y: -1 }, [], width, height)
    const history = createMarkHistory()
    let tool = '', color = COLORS[0], live = null, takenAt = 0
    let k = 1 // pixels of the picture in one of the page's
    const at = e => { const r = view.getBoundingClientRect(); return { x: (e.clientX - r.left) * k, y: (e.clientY - r.top) * k } }
    const inside = (p, r) => p.x >= r.x && p.y >= r.y && p.x <= r.x + r.w && p.y <= r.y + r.h
    const span = (a, b) => region({ x: a.x, y: a.y, w: b.x - a.x, h: b.y - a.y }, width, height)

    // Over the screen it was taken from it has its own size (the window's is rounded to the page's
    // pixels). Elsewhere it is as large as fits with room for the toolbar, never enlarged.
    function fit() {
        k = devicePixelRatio
        if (!over) k = Math.max(k, width / (innerWidth - 32), height / (innerHeight - 112))
        Object.assign(view.style, { width: width / k + 'px', height: height / k + 'px' })
        place()
    }
    function place() {
        const r = (live?.kind === 'select' && live.area) || area || hover
        Object.assign(frame.style, { left: r.x / k + 'px', top: r.y / k + 'px', width: r.w / k + 'px', height: r.h / k + 'px' })
        frame.dataset.state = area ? tool ? 'mark' : 'taken' : 'look'
        size.textContent = `${r.w} × ${r.h}`
        size.classList.toggle('in', r.y / k < 28)
        bar.hidden = !area || !!live && live.kind !== 'mark'
        if (bar.hidden) return
        // Under the region at its right end; over it, or in it, where the screen ends.
        const v = view.getBoundingClientRect(), b = bar.getBoundingClientRect(), gap = 8
        const top = v.top + r.y / k, bottom = top + r.h / k
        const y = bottom + gap + b.height <= innerHeight ? bottom + gap : top - gap - b.height >= 0 ? top - gap - b.height : bottom - gap - b.height
        const x = v.left + (r.x + r.w) / k - b.width
        Object.assign(bar.style, { left: Math.max(gap, Math.min(x, innerWidth - b.width - gap)) + 'px', top: Math.min(y, innerHeight - b.height - gap) + 'px' })
    }
    function paint(target = ctx, r = area) {
        target.clearRect(0, 0, width, height)
        if (!r) return
        target.save()
        target.beginPath(); target.rect(r.x, r.y, r.w, r.h); target.clip()
        for (const mark of live?.kind === 'mark' ? [...history.marks, live] : history.marks) drawMark(target, mark, picture)
        target.restore()
    }
    function sync() {
        for (const b of bar.querySelectorAll('[data-tool]')) b.setAttribute('aria-pressed', b.dataset.tool === tool)
        for (const b of bar.querySelectorAll('[data-color]')) b.setAttribute('aria-pressed', b.dataset.color === color)
        bar.querySelector('[data-do=undo]').disabled = !history.canUndo
        bar.querySelector('[data-do=redo]').disabled = !history.canRedo
        bar.querySelector('[data-do=clear]').disabled = !history.canClear
        const active = document.activeElement
        if (!active || !layer.contains(active) || active.disabled) layer.focus()
        paint()
        place()
    }
    const add = mark => { history.push(mark); sync() }
    function reset() { area = live = null; tool = ''; history.reset(); sync() }

    function write(point, e) {
        const field = el('input', 'cap-text')
        const pos = clampTextInputPos(e.clientX, e.clientY, innerWidth, innerHeight)
        Object.assign(field.style, { left: pos.x + 'px', top: pos.y + 'px', color })
        field.setAttribute('aria-label', tt('文字', 'Text'))
        layer.append(field)
        const ink = color
        let done = false
        const finish = keep => {
            if (done) return
            done = true
            const text = field.value.trim()
            field.remove()
            layer.focus()
            if (keep && text) add({ tool: 'text', color: ink, scale: k, points: [point], text })
        }
        field.onkeydown = ev => {
            ev.stopPropagation()
            if (isImeComposing(ev)) return
            if (ev.key === 'Enter') finish(true)
            if (ev.key === 'Escape') finish(false)
        }
        field.onblur = () => finish(true)
        requestAnimationFrame(() => field.focus())
    }

    view.onpointerdown = e => {
        if (e.button) return
        const p = at(e), handle = e.target.dataset?.handle
        if (!area) live = { kind: 'select', from: p }
        else if (tool === 'text') { if (inside(p, area)) { e.preventDefault(); write(p, e) } return }
        else if (tool) { if (!inside(p, area)) return; live = { kind: 'mark', tool, color, scale: k, points: [p] } }
        else if (handle) live = { kind: 'resize', from: p, area, handle }
        else if (inside(p, area)) live = { kind: 'move', from: p, area }
        else return
        view.setPointerCapture(e.pointerId)
        if (live.kind === 'select') onSelect?.()
        place()
    }
    view.onpointermove = e => {
        const p = at(e)
        if (!live) {
            if (!area) { hover = under(p, windows, width, height); place() }
            return
        }
        const dx = p.x - live.from?.x, dy = p.y - live.from?.y
        if (live.kind === 'select') live.area = span(live.from, p)
        else if (live.kind === 'resize') area = resized(live.area, live.handle, dx, dy, width, height)
        else if (live.kind === 'move') area = moved(live.area, dx, dy, width, height)
        else if (live.tool === 'pen') live.points.push(p)
        else live.points[1] = p
        if (live.kind !== 'select') paint()
        place()
    }
    view.onpointerup = () => {
        const was = live
        live = null
        if (!was) return
        if (was.kind === 'select') { area = was.area || hover; takenAt = performance.now() }
        if (was.kind === 'mark' && was.points.length > 1) return add(was)
        sync()
    }
    view.onpointercancel = () => { live = null; sync() }
    view.onpointerleave = () => { if (!area && !live) { hover = under({ x: -1, y: -1 }, [], width, height); place() } }
    // The second click of the pair that took the region does not finish it.
    view.ondblclick = e => { if (area && !tool && performance.now() - takenAt > 500 && inside(at(e), area)) finish() }

    const result = () => new Promise(resolve => {
        const top = document.createElement('canvas'), out = document.createElement('canvas')
        top.width = width; top.height = height
        paint(top.getContext('2d'))
        out.width = area.w; out.height = area.h
        for (const c of [picture, top]) out.getContext('2d').drawImage(c, area.x, area.y, area.w, area.h, 0, 0, area.w, area.h)
        out.toBlob(resolve, 'image/png')
    })
    function close() {
        if (!layer.isConnected) return
        removeEventListener('resize', fit)
        layer.remove()
        returnTo?.focus?.()
        onClose?.()
    }
    const run = {
        undo() { if (history.undo()) sync() },
        redo() { if (history.redo()) sync() },
        clear() { if (history.clear()) sync() },
        cancel: close,
        async copy() {
            try {
                // Safari takes the picture as a promise only: made after a wait it is no longer the click's.
                await navigator.clipboard.write([new ClipboardItem({ 'image/png': result() })])
            } catch { return toast(tt('无法复制图片', 'Unable to copy the image'), { error: true }) }
            close()
            toast(tt('已复制', 'Copied'))
        },
        async insert() {
            const blob = await result()
            await insert(blob)
            close()
        },
    }
    const finish = () => insert ? run.insert() : run.copy()
    // Esc and the right button take back one thing at a time: the tool, the region, the screenshot.
    function back() {
        if (live) { live = null; sync() }
        else if (tool) { tool = ''; sync() }
        else if (area) reset()
        else close()
    }
    layer.oncontextmenu = e => { e.preventDefault(); back() }
    bar.onclick = e => {
        const b = e.target.closest('button')
        if (!b) return
        if (b.dataset.tool) { tool = tool === b.dataset.tool ? '' : b.dataset.tool; sync() }
        if (b.dataset.color) { color = b.dataset.color; sync() }
        if (b.dataset.do) run[b.dataset.do]()
    }
    layer.onkeydown = e => {
        e.stopPropagation()
        const pressed = combo(e)
        if (pressed === 'escape') { e.preventDefault(); back() }
        else if (pressed === 'enter' && !e.target.closest('button')) { e.preventDefault(); if (area) finish() }
        else if (pressed === 'mod+c' && area) { e.preventDefault(); run.copy() }
        else if (pressed === 'mod+z') { e.preventDefault(); run.undo() }
        else if (pressed === 'mod+shift+z' || pressed === 'mod+y') { e.preventDefault(); run.redo() }
        else if (e.key === 'Tab') {
            const all = [...bar.querySelectorAll('button:not(:disabled)')], edge = e.shiftKey ? all[0] : all[all.length - 1]
            if (bar.hidden || document.activeElement === edge || document.activeElement === layer && e.shiftKey) {
                e.preventDefault()
                if (!bar.hidden) (e.shiftKey ? all[all.length - 1] : all[0]).focus()
            }
        }
    }
    addEventListener('resize', fit)
    fit()
    sync()
    return { reset, close }
}
