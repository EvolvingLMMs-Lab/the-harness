// Resizable sashes between workbench regions: the unified primary left rail (shared across
// Messages, Workspace, Calendar, Customize, and Settings nav), the right side panel, the
// bottom terminal drawer, and the Customizations split list (Skills, Rules, Memory, Tree).
import { tt } from './i18n.js'
import { prefs } from './prefs.js'

export const PARTS = {
    side: { axis: 'x', base: 232, min: 180, max: 440, grows: 1, of: '.pg-settings.open nav, .pg-side, .msg-side, .cust-nav-col, .pc-left', zh: '侧边栏', en: 'the sidebar' },
    panel: { axis: 'x', base: 540, min: 320, max: 1100, grows: -1, of: '.pg-panel', zh: '右侧边栏', en: 'the right side panel' },
    terminal: { axis: 'y', base: 240, min: 140, max: 620, grows: -1, of: '.pg-term-drawer', zh: '终端高度', en: 'the terminal height' },
    custom: { axis: 'x', base: 280, min: 200, max: 560, grows: 1, of: '.cu-left', zh: '自定义左栏', en: 'the customizations list' },
}

export function defaultSize(part) {
    const p = PARTS[part]
    if (!p) return 0
    if (part === 'side') {
        if (typeof getComputedStyle === 'function' && typeof document !== 'undefined' && document.documentElement) {
            const raw = getComputedStyle(document.documentElement).getPropertyValue('--side-width')
            const parsed = parseFloat(raw)
            if (Number.isFinite(parsed) && parsed > 0) return Math.round(parsed)
        }
        if (typeof innerWidth === 'number' && innerWidth <= 1020) return 204
    }
    return p.base
}

function activePart(s) {
    return s.dataset.sash
}

const ROOM_X = 400
const ROOM_Y = 220
const STEP = 16

const visible = (node) => !!(node && node.getClientRects && node.getClientRects().length)

// Resolve the currently visible element controlled by a sash part.
// When a specific sash element is interacted with, prefer its adjacent sibling so the
// primary left-rail sash works identically in both the main workbench and Settings.
export function activeNode(part, sashEl = null) {
    const p = PARTS[part]
    if (!p) return null
    if (sashEl) {
        const sibling = p.grows === 1 ? sashEl.previousElementSibling : sashEl.nextElementSibling
        if (visible(sibling) && (!sibling.matches || sibling.matches(p.of))) return sibling
    }
    for (const node of document.querySelectorAll(p.of)) {
        if (visible(node)) return node
    }
    return null
}

export function sashHtml(part) {
    const p = PARTS[part]
    const vertical = p.axis !== 'y'
    const what = vertical
        ? tt(`拖动调整${p.zh}的宽度 · 双击恢复`, `Drag to resize ${p.en} · double-click to reset`)
        : tt(`拖动调整${p.zh} · 双击恢复`, `Drag to resize ${p.en} · double-click to reset`)
    return `<div class="sash${vertical ? '' : ' sash-y'}" data-sash="${part}" role="separator" aria-orientation="${vertical ? 'vertical' : 'horizontal'}" tabindex="0" aria-label="${escAttr(tt(p.zh, p.en))}" title="${escAttr(what)}"></div>`
}

function escAttr(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')
}

const variable = (part) => (PARTS[part].axis === 'y' ? `--h-${part}` : `--w-${part}`)
function set(part, size) {
    if (size === null) document.documentElement.style.removeProperty(variable(part))
    else document.documentElement.style.setProperty(variable(part), `${size}px`)
}

export function limit(part, sashEl = null) {
    const p = PARTS[part], node = activeNode(part, sashEl)
    if (p.axis === 'y') {
        const parent = node && node.parentElement ? node.parentElement.getBoundingClientRect().height : innerHeight
        return Math.max(p.min, Math.min(p.max, Math.floor(parent - ROOM_Y)))
    }
    const rect = (selector) => {
        for (const n of document.querySelectorAll(selector)) {
            if (visible(n)) return n.getBoundingClientRect().width
        }
        return 0
    }
    const inSettings = !!(node && node.closest && node.closest('.pg-settings.open'))
    const others = part === 'side' ? (inSettings ? 0 : rect('.pg-panel')) : part === 'panel' ? rect('.pg-side') : 0
    const all = (inSettings || part === 'custom') && node && node.parentElement
        ? node.parentElement.getBoundingClientRect().width
        : innerWidth - (part === 'side' || part === 'panel' ? rect('.pg-rail') : 0)
    const room = part === 'custom' ? Math.min(ROOM_X, Math.floor(all * 0.4)) : ROOM_X
    return Math.max(p.min, Math.min(p.max, Math.floor(all - others - room)))
}

const clamp = (part, size, sashEl = null) => Math.round(Math.max(PARTS[part].min, Math.min(limit(part, sashEl), size)))

function now(part, sashEl = null) {
    const p = PARTS[part], node = activeNode(part, sashEl)
    if (node) {
        const r = node.getBoundingClientRect()
        return p.axis === 'y' ? r.height : r.width
    }
    return prefs.get(`layout.${part}`, defaultSize(part))
}

function keep(part, size) {
    set(part, size)
    prefs.set(`layout.${part}`, size)
    const value = size === null ? defaultSize(part) : size
    for (const s of document.querySelectorAll(`.sash[data-sash="${part}"]`)) s.setAttribute('aria-valuenow', value)
    dispatchEvent(new Event('resize'))
}

export function start() {
    for (const part of Object.keys(PARTS)) {
        const kept = prefs.get(`layout.${part}`, null)
        if (typeof kept === 'number' && kept >= PARTS[part].min) set(part, Math.min(kept, PARTS[part].max))
    }
    let drag = null
    document.addEventListener('pointerdown', (e) => {
        const s = e.target.closest && e.target.closest('.sash')
        if (!s || e.button !== 0) return
        e.preventDefault()
        const part = activePart(s), p = PARTS[part]
        if (!p) return
        drag = { part, s, axis: p.axis, pos: p.axis === 'y' ? e.clientY : e.clientX, from: now(part, s), size: null }
        s.setPointerCapture(e.pointerId)
        s.classList.add('on')
        document.body.classList.add(p.axis === 'y' ? 'sashing-y' : 'sashing')
    })
    document.addEventListener('pointermove', (e) => {
        if (!drag) return
        const cur = drag.axis === 'y' ? e.clientY : e.clientX
        drag.size = clamp(drag.part, drag.from + (cur - drag.pos) * PARTS[drag.part].grows, drag.s)
        set(drag.part, drag.size)
    })
    const end = () => {
        if (!drag) return
        drag.s.classList.remove('on')
        document.body.classList.remove('sashing', 'sashing-y')
        if (drag.size !== null) keep(drag.part, drag.size)
        drag = null
    }
    document.addEventListener('pointerup', end)
    document.addEventListener('pointercancel', end)
    document.addEventListener('dblclick', (e) => {
        const s = e.target.closest && e.target.closest('.sash')
        if (s && PARTS[activePart(s)]) keep(activePart(s), null)
    })
    document.addEventListener('keydown', (e) => {
        const s = e.target.classList && e.target.classList.contains('sash') ? e.target : null
        if (!s) return
        const part = activePart(s), p = PARTS[part]
        if (!p) return
        const dec = p.axis === 'y' ? 'ArrowDown' : 'ArrowLeft'
        const inc = p.axis === 'y' ? 'ArrowUp' : 'ArrowRight'
        const dir = e.key === dec ? -1 : e.key === inc ? 1 : 0
        if (dir) { e.preventDefault(); keep(part, clamp(part, now(part, s) + dir * STEP * (p.axis === 'y' ? 1 : p.grows), s)) }
        else if (e.key === 'Home') { e.preventDefault(); keep(part, p.min) }
        else if (e.key === 'End') { e.preventDefault(); keep(part, limit(part, s)) }
        else if (e.key === 'Enter') { e.preventDefault(); keep(part, null) }
    })
    addEventListener('resize', () => {
        if (drag) return
        for (const part of Object.keys(PARTS)) {
            const kept = prefs.get(`layout.${part}`, null)
            if (typeof kept !== 'number') continue
            if (activeNode(part)) set(part, Math.min(kept, limit(part)))
        }
    })
}
