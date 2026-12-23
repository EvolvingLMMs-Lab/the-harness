// A screenshot, a region of it, and marks on it (Alt+A, or the scissors in the composer).
// The picture stays in this page until the owner copies it or puts it in a message.
import { tt } from './i18n.js'
import { el, toast } from './ui.js'
import { icon } from './icons.js'

const COLORS = ['#f04747', '#f5b83d', '#3ba55d', '#3d8bf5', '#ffffff', '#111111']
const TOOLS = [['rect', 'square', '矩形', 'Rectangle'], ['arrow', 'arrow', '箭头', 'Arrow'], ['pen', 'edit', '画笔', 'Pen'],
    ['text', 'text', '文字', 'Text'], ['mosaic', 'mosaic', '马赛克', 'Mosaic']]
let open = null

async function shot() {
    const stream = await navigator.mediaDevices.getDisplayMedia({ video:true, audio:false })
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

// The part of `r` = {x, y, w, h} inside the picture, whichever corner it was drawn from; whole pixels.
export function region(r, width, height) {
    const left = Math.max(0, Math.round(Math.min(r.x, r.x + r.w))), top = Math.max(0, Math.round(Math.min(r.y, r.y + r.h)))
    const right = Math.min(width, Math.round(Math.max(r.x, r.x + r.w))), bottom = Math.min(height, Math.round(Math.max(r.y, r.y + r.h)))
    return right - left < 4 || bottom - top < 4 ? null : { x:left, y:top, w:right - left, h:bottom - top }
}

function drawMark(ctx, mark, picture, scale) {
    const { tool, color, points } = mark, [a] = points, b = points[points.length - 1], width = 3 * scale
    ctx.save()
    Object.assign(ctx, { strokeStyle:color, fillStyle:color, lineWidth:width, lineCap:'round', lineJoin:'round' })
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
        ctx.font = `600 ${18 * scale}px system-ui, sans-serif`
        ctx.textBaseline = 'top'
        ctx.fillText(mark.text, a.x, a.y)
    } else if (tool === 'mosaic') {
        const r = region({ x:a.x, y:a.y, w:b.x - a.x, h:b.y - a.y }, picture.width, picture.height)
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

// `insert(file)`: puts the picture in the message being written; absent where there is none.
export async function capture({ insert } = {}) {
    if (open) return
    open = true
    let picture
    try { picture = await shot() } catch (e) {
        open = null
        if (e?.name !== 'NotAllowedError' && e?.name !== 'AbortError') toast(tt('无法截图', 'Unable to capture the screen'), { error:true })
        return
    }
    edit(picture, insert)
}

export function edit(picture, insert) {
    const name = tt('截图', 'Screenshot'), returnTo = document.activeElement
    const layer = el('div', 'cap', `<div class="cap-stage"><canvas></canvas></div>
        <div class="cap-bar" role="toolbar" aria-label="${name}">
          ${TOOLS.map(([id, glyph, zh, en]) => `<button type="button" data-tool="${id}" aria-pressed="false" aria-label="${tt(zh, en)}" title="${tt(zh, en)}">${icon(glyph)}</button>`).join('')}
          <span class="cap-colors">${COLORS.map((c, i) => `<button type="button" data-color="${c}" aria-pressed="${!i}" aria-label="${c}" style="--c:${c}"></button>`).join('')}</span>
          <button type="button" data-do="undo" aria-label="${tt('撤销', 'Undo')}" title="${tt('撤销', 'Undo')} · Ctrl+Z">${icon('rewind')}</button>
          <button type="button" data-do="redo" aria-label="${tt('重做', 'Redo')}" title="${tt('重做', 'Redo')} · Ctrl+Y">${icon('forward')}</button>
          <button type="button" data-do="clear" aria-label="${tt('清空', 'Clear')}" title="${tt('清空', 'Clear')}">${icon('trash')}</button>
          <span class="cap-gap"></span>
          <button type="button" class="btn quiet" data-do="cancel">${tt('取消', 'Cancel')}</button>
          <button type="button" class="btn quiet" data-do="copy">${tt('复制', 'Copy')}</button>
          ${insert ? `<button type="button" class="btn" data-do="insert">${tt('插入', 'Insert')}</button>` : ''}
        </div>`)
    layer.setAttribute('role', 'dialog')
    layer.setAttribute('aria-modal', 'true')
    layer.setAttribute('aria-label', name)
    layer.dataset.modalOverlay = ''
    layer.tabIndex = -1
    document.body.append(layer)
    layer.focus()
    const canvas = layer.querySelector('canvas'), ctx = canvas.getContext('2d')
    canvas.width = picture.width; canvas.height = picture.height
    let area = null, tool = '', color = COLORS[0], marks = [], undone = [], live = null
    const scale = () => canvas.width / canvas.getBoundingClientRect().width
    const paint = (target = ctx, shade = true) => {
        target.drawImage(picture, 0, 0)
        for (const mark of [...marks, ...(live && live.tool !== 'region' ? [live] : [])]) drawMark(target, mark, picture, mark.scale)
        if (!shade) return
        const r = live?.tool === 'region' ? region(box(live), canvas.width, canvas.height) : area
        if (!r) { if (!tool) { ctx.fillStyle = 'rgba(0,0,0,.28)'; ctx.fillRect(0, 0, canvas.width, canvas.height) } return }
        ctx.fillStyle = 'rgba(0,0,0,.5)'
        ctx.beginPath()
        ctx.rect(0, 0, canvas.width, canvas.height); ctx.rect(r.x, r.y, r.w, r.h)
        ctx.fill('evenodd')
        ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.5 * scale()
        ctx.strokeRect(r.x, r.y, r.w, r.h)
    }
    const box = m => { const a = m.points[0], b = m.points[m.points.length - 1]; return { x:a.x, y:a.y, w:b.x - a.x, h:b.y - a.y } }
    const sync = () => {
        layer.querySelectorAll('[data-tool]').forEach(b => b.setAttribute('aria-pressed', b.dataset.tool === tool))
        layer.querySelectorAll('[data-color]').forEach(b => b.setAttribute('aria-pressed', b.dataset.color === color))
        layer.querySelector('[data-do=undo]').disabled = layer.querySelector('[data-do=clear]').disabled = !marks.length
        layer.querySelector('[data-do=redo]').disabled = !undone.length
        paint()
    }
    const add = mark => { marks.push(mark); undone = []; sync() }
    const at = e => { const r = canvas.getBoundingClientRect(), k = canvas.width / r.width; return { x:(e.clientX - r.left) * k, y:(e.clientY - r.top) * k } }
    function write(point, e) {
        const field = el('input', 'cap-text')
        Object.assign(field.style, { left:e.clientX + 'px', top:e.clientY + 'px', color })
        layer.append(field)
        const k = scale(), ink = color
        let done = false
        const finish = keep => {
            if (done) return
            done = true
            const text = field.value.trim()
            field.remove()
            layer.focus()
            if (keep && text) add({ tool:'text', color:ink, scale:k, points:[point], text })
        }
        field.onkeydown = ev => {
            ev.stopPropagation()
            if (ev.isComposing) return
            if (ev.key === 'Enter') finish(true)
            if (ev.key === 'Escape') finish(false)
        }
        field.onblur = () => finish(true)
        requestAnimationFrame(() => field.focus())
    }
    canvas.onpointerdown = e => {
        if (e.button) return
        if (tool === 'text') { e.preventDefault(); return write(at(e), e) }
        canvas.setPointerCapture(e.pointerId)
        live = { tool:tool || 'region', color, scale:scale(), points:[at(e)] }
    }
    canvas.onpointermove = e => {
        if (!live) return
        if (live.tool === 'pen') live.points.push(at(e))
        else live.points[1] = at(e)
        paint()
    }
    canvas.onpointerup = canvas.onpointercancel = () => {
        const mark = live
        live = null
        if (!mark) return
        if (mark.tool === 'region') { area = mark.points[1] ? region(box(mark), canvas.width, canvas.height) : null; paint() }
        else if (mark.points.length > 1) add(mark)
        else paint()
    }
    const result = () => new Promise(resolve => {
        const whole = document.createElement('canvas')
        whole.width = canvas.width; whole.height = canvas.height
        paint(whole.getContext('2d'), false)
        const r = area || { x:0, y:0, w:canvas.width, h:canvas.height }, out = document.createElement('canvas')
        out.width = r.w; out.height = r.h
        out.getContext('2d').drawImage(whole, r.x, r.y, r.w, r.h, 0, 0, r.w, r.h)
        out.toBlob(resolve, 'image/png')
    })
    const close = () => { open = null; layer.remove(); returnTo?.focus?.() }
    const run = {
        undo() { if (marks.length) { undone.push(marks.pop()); sync() } },
        redo() { if (undone.length) { marks.push(undone.pop()); sync() } },
        clear() { undone = [...marks].reverse(); marks = []; sync() },
        cancel:close,
        async copy() {
            try {
                await navigator.clipboard.write([new ClipboardItem({ 'image/png':await result() })])
                close()
                toast(tt('已复制', 'Copied'))
            } catch { toast(tt('无法复制图片', 'Unable to copy the image'), { error:true }) }
        },
        async insert() {
            const blob = await result()
            close()
            insert(new File([blob], tt('截图', 'screenshot') + '.png', { type:'image/png' }))
        },
    }
    layer.onclick = e => {
        const b = e.target.closest('button')
        if (!b) return
        if (b.dataset.tool) { tool = tool === b.dataset.tool ? '' : b.dataset.tool; sync() }
        if (b.dataset.color) { color = b.dataset.color; sync() }
        if (b.dataset.do) run[b.dataset.do]()
    }
    layer.onkeydown = e => {
        e.stopPropagation()
        if (e.key === 'Escape') { e.preventDefault(); close() }
        else if (e.key === 'Enter' && !e.target.closest('button')) { e.preventDefault(); insert ? run.insert() : run.copy() }
        else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); e.shiftKey ? run.redo() : run.undo() }
        else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') { e.preventDefault(); run.redo() }
        else if (e.key === 'Tab') {
            const all = [...layer.querySelectorAll('button:not(:disabled)')], edge = e.shiftKey ? all[0] : all[all.length - 1]
            if (document.activeElement === edge || document.activeElement === layer && e.shiftKey) { e.preventDefault(); (e.shiftKey ? all[all.length - 1] : all[0]).focus() }
        }
    }
    sync()
}
