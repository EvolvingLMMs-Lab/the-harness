// The layer every screen shares. A screen is built from these and nothing of its own kind:
//
//   states     loading(), empty(), problem(): with the screen's normal drawing, the four states
//              each screen has. problem() is the error card: what went wrong, what to do, where
//              the log is, and a way to try again.
//   actions    on(name, run) and data-act="name" on a button: one click handler for the whole
//              page. A handler that returns a promise locks its button until it settles, so a
//              click answers at once (the button shows it is working) and cannot fire twice.
//   buttons    ic(): an icon button always has a name and a tooltip (with its shortcut).
//   dialogs    dialog(), confirm(), ask(): the keyboard stays inside, Enter is the main button,
//              Esc cancels, clicking the backdrop preserves focus and highlights the dismiss
//              button, and the focus goes back to where it was.
//   menus      menu(): a popup list for the arrow keys, Enter and Esc as well as the mouse.
//   choices    radios(): a group of radio buttons under the arrows
//   feedback   toast() (with one action, as in "Saved" and Undo) and said() for a failure's reason and fix, flash() beside a control
//              that was just saved, copy().
import { esc, language, sectionName, tt } from './i18n.js'
import { icon } from './icons.js'
import { combo, label as keyLabel } from './keys.js'

export const $ = (s, root = document) => root.querySelector(s)
export const $$ = (s, root = document) => [...root.querySelectorAll(s)]
export function el(tag, cls, html) {
    const d = document.createElement(tag)
    if (cls) d.className = cls
    if (html !== undefined) d.innerHTML = html
    return d
}
// Active Top Layer host: when a modal <dialog> is open via showModal(), floating menus,
// tooltips, and toasts must mount inside that <dialog> so they render above it instead of
// behind the browser Top Layer (and stay interactive while document.body is inert).
export function overlayHost() {
    if (typeof document === 'undefined') return null
    if (typeof document.querySelectorAll === 'function') {
        const openDialogs = document.querySelectorAll('dialog[open]')
        if (openDialogs && openDialogs.length) return openDialogs[openDialogs.length - 1]
    }
    return document.body
}

// Shared overlay catalog (single source of truth for focus guards & native WebView occlusion):
//   - MODAL_OVERLAY_SELECTOR: full-viewport scrims / modals / sheets that always occlude or dim the canvas
//   - FLOATING_OVERLAY_SELECTOR: anchored popovers / menus / drawers that only occlude the region they intersect
export const MODAL_OVERLAY_SELECTOR = '.pg-layer.open, .pg-settings.open, .pal-layer, [data-modal-overlay], dialog[open]'
export const FLOATING_OVERLAY_SELECTOR = '.menu, .ctx-pop, .rail-requests, .us-agent-menu, .pc-pop, .pg-bg-pop, .pg-ac, .cm-mention-pop, .sp-search-pop, .app.side-open .pg-side'
export const INTERACTIVE_OVERLAY_SELECTOR = `${MODAL_OVERLAY_SELECTOR}, ${FLOATING_OVERLAY_SELECTOR}`

function isOverlayVisible(el) {
    if (!el || el.hidden) return false
    const st = typeof getComputedStyle === 'function' ? getComputedStyle(el) : null
    if (st && (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0')) return false
    return true
}

export function rectsIntersect(a, b) {
    if (!a || !b) return false
    if (!(a.width > 0 && a.height > 0 && b.width > 0 && b.height > 0)) return false
    return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top
}

export function hasOpenOverlay(selector = INTERACTIVE_OVERLAY_SELECTOR) {
    if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return false
    for (const el of document.querySelectorAll(selector)) {
        if (isOverlayVisible(el)) return true
    }
    return false
}

export function hasOverlayOccluding(targetRect) {
    if (hasOpenOverlay(MODAL_OVERLAY_SELECTOR)) return true
    if (!targetRect || typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return false
    for (const el of document.querySelectorAll(FLOATING_OVERLAY_SELECTOR)) {
        if (!isOverlayVisible(el)) continue
        if (typeof el.getBoundingClientRect !== 'function') return true
        if (rectsIntersect(el.getBoundingClientRect(), targetRect)) return true
    }
    return false
}

// ── states ──
export const loading = (text) => `<div class="st st-load" role="status"><span class="spin"></span>${esc(text || tt('正在加载…', 'Loading…'))}</div>`
export const empty = (title, text = '', more = '') => `<div class="st st-empty"><b>${esc(title)}</b>${text ? `<span>${esc(text)}</span>` : ''}${more}</div>`
// p: what api.js keeps of a failure ({error, fix, log}); retry: the action a click runs again.
// What only the host's own words say, on a Chinese page: not a sentence for a person to read there.
const inner = (text) => language() === 'zh' && Boolean(text) && !/[\u4e00-\u9fff]/.test(text)
// A failure in one line: what the host says of it where a person can read that, else `otherwise`.
export const reasonIn = (said, otherwise) => (said?.error && !inner(said.error) ? said.error : otherwise)

// `html`, or inside "Details" where `text` is no sentence for a person to read here.
export const folded = (text, html) => (inner(text) ? `<details class="told"><summary>${tt('详情', 'Details')}</summary>${html}</details>` : html)

export function problem(p, { title, retry, more = '' } = {}) {
    const said = p || {}
    const why = `<span class="why">${esc(said.error || tt('未返回具体原因。', 'No details returned.'))}</span>`
        + (said.fix ? `<span class="fix">${esc(said.fix)}</span>` : '')
        + (said.log ? `<small>${esc(tt('日志：', 'Log: '))}${esc(said.log)}</small>` : '')
    return `<div class="st st-problem" role="alert"><b>${icon('alert')}<span>${esc(title || tt('加载失败', 'Failed to load'))}</span></b>`
        + folded(said.error, why)
        + (retry || more ? `<div class="st-acts">${retry ? `<button type="button" class="b" data-act="${esc(retry)}">${icon('retry')}${esc(tt('重试', 'Try again'))}</button>` : ''}${more}</div>` : '')
        + `</div>`
}

// ── actions ──
const actions = new Map()
export function on(name, run) { actions.set(name, run) }
export function off(name, run) { if (!run || actions.get(name) === run) actions.delete(name) }
// While `promise` runs the control shows it and takes no more clicks.
export function lock(node, promise) {
    if (!node || !promise || typeof promise.then !== 'function') return promise
    node.setAttribute('aria-busy', 'true')
    const release = () => node.removeAttribute('aria-busy')
    promise.then(release, release)
    return promise
}
const locked = (node) => node.getAttribute('aria-busy') === 'true' || node.disabled || node.getAttribute('aria-disabled') === 'true'
export function wireActions(root) {
    root.addEventListener('click', (e) => {
        const node = e.target.closest('[data-act]')
        if (!node || !root.contains(node)) return
        const run = actions.get(node.dataset.act)
        if (!run) return
        e.preventDefault()
        if (locked(node)) return
        lock(node, run(node, e))
    })
}
// For a control wired by hand (inside a dialog): press(button, async () => …).
export function press(node, run) {
    if (!node) return
    node.addEventListener('click', (e) => { e.preventDefault(); if (!locked(node)) lock(node, run(e)) })
}

// ── buttons ──
export function ic(name, text, { act: action, arg, keys = '', cls = '', attrs = '' } = {}) {
    return `<button type="button" class="pg-ic${cls ? ' ' + cls : ''}"${action ? ` data-act="${esc(action)}"` : ''}${arg != null ? ` data-arg="${esc(arg)}"` : ''} aria-label="${esc(text)}" data-tip="${esc(text)}"${keys ? ` data-keys="${esc(keys)}"` : ''}${attrs ? ' ' + attrs : ''}>${icon(name)}</button>`
}
// a two-state switch; `attrs`: further attributes (data-act and its data)
export function toggle(on, label = '', attrs = '') { return `<button type="button" class="tog${on ? ' on' : ''}" role="switch" aria-checked="${on ? 'true' : 'false'}" aria-label="${esc(label)}"${attrs ? ' ' + attrs : ''}></button>` }
export function steps(names, n) {
    return `<div class="steps">${names.map((s, i) => `<span class="${i === n ? 'on' : i < n ? 'done' : ''}">${i + 1} ${esc(s)}</span>`).join('')}</div>`
}

// True when scrolling `scrollTarget` can move `anchor` on screen (the viewport/document
// itself or an ancestor container of `anchor`). Unrelated scrollable panes — such as the
// chat feed auto-scrolling while logs stream in — must not dismiss anchored popups/tooltips.
export function scrollAffectsTarget(scrollTarget, anchor) {
    if (!scrollTarget || !anchor) return false
    if (scrollTarget === document || scrollTarget === globalThis.window) return true
    if (scrollTarget === document.documentElement || scrollTarget === document.body) return true
    return typeof scrollTarget.contains === 'function' && scrollTarget.contains(anchor)
}

// ── tooltips: any element with data-tip, under the pointer after a moment or under the
// keyboard's focus at once; the shortcut (data-keys) beside the name ──
let tipNode = null, tipFor = null, tipTimer = null, tipPending = null
function showTip(target) {
    hideTip()
    const text = target.dataset.tip
    if (!text || !document.contains(target)) return
    tipFor = target
    tipNode = el('div', 'tip', esc(text) + (target.dataset.keys ? `<kbd>${esc(target.dataset.keys)}</kbd>` : ''))
    tipNode.setAttribute('role', 'tooltip')
    ;(overlayHost() || document.body).append(tipNode)
    const r = target.getBoundingClientRect(), w = tipNode.offsetWidth, h = tipNode.offsetHeight
    const left = Math.max(4, Math.min(innerWidth - w - 4, r.left + r.width / 2 - w / 2))
    let below = r.bottom + 6 + h <= innerHeight
    const nativeStage = typeof document.querySelector === 'function' ? document.querySelector('.br-stage.is-native') : null
    if (nativeStage && typeof nativeStage.getBoundingClientRect === 'function') {
        const sr = nativeStage.getBoundingClientRect()
        const belowRect = { left, right: left + w, top: r.bottom + 6, bottom: r.bottom + 6 + h, width: w, height: h }
        if (below && rectsIntersect(belowRect, sr) && r.top - h - 6 >= 4) below = false
    }
    tipNode.style.left = left + 'px'
    tipNode.style.top = (below ? r.bottom + 6 : Math.max(4, r.top - h - 6)) + 'px'
}
function hideTip() {
    clearTimeout(tipTimer)
    tipTimer = null; tipPending = null
    if (tipNode) tipNode.remove()
    tipNode = null; tipFor = null
}
export function tips(root) {
    root.addEventListener('mouseover', (e) => {
        const b = e.target.closest('[data-tip]')
        if (!b || b === tipFor) return
        clearTimeout(tipTimer)
        tipPending = b
        tipTimer = setTimeout(() => showTip(b), 450)
    })
    root.addEventListener('mouseout', (e) => {
        const b = e.target.closest('[data-tip]')
        if (b && !b.contains(e.relatedTarget)) hideTip()
    })
    root.addEventListener('focusin', (e) => {
        const b = e.target.closest('[data-tip]')
        if (b && b.matches(':focus-visible')) showTip(b)
    })
    root.addEventListener('focusout', hideTip)
    root.addEventListener('mousedown', hideTip, true)
    root.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideTip() }, true)
    addEventListener('scroll', (e) => {
        const target = tipFor || tipPending
        if (target && scrollAffectsTarget(e.target, target)) hideTip()
    }, true)
}

// ── where the keyboard goes back to ──
// The control as it is now: the part of the page that it is in may have been drawn again meanwhile.
const still = (node) => {
    if (!node || node === document.body || document.contains(node)) return node
    const known = [...node.attributes].filter(({ name }) => name === 'id' || /^data-(?!tip$|keys$)/.test(name))
    return known.length ? document.querySelector(node.localName + known.map(({ name, value }) => `[${name}="${CSS.escape(value)}"]`).join('')) : null
}
function giveBack(node, otherwise = null) {
    const to = [still(node), otherwise].find((one) => one && one !== document.body && one.getClientRects().length)
    if (to) to.focus({ preventScroll: true })
}
// A part of the page that opens and closes, by its name: what had the keyboard when it opened has it again once it is closed, unless the person
// has put the keyboard elsewhere meanwhile. `otherwise` has it when that is not there any more.
const openers = new Map()
export function opening(part) { openers.set(part, document.activeElement) }
export function closed(part, root, otherwise) {
    const from = openers.get(part), at = document.activeElement
    openers.delete(part)
    if (!at || at === document.body || root?.contains(at)) giveBack(from, otherwise)
}

// ── dialogs ──
const FOCUSABLE = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
const reachable = (root) => $$(FOCUSABLE, root).filter((n) => !n.disabled && n.type !== 'hidden' && n.offsetParent !== null)
const mainButton = (d) => d.querySelector('.btn[data-default]:not([disabled])') || $$('.btn:not(.quiet):not([disabled])', d).pop()
let returnTo = null

// Put the keyboard where a dialog (or its new step) begins: its first field, else its main button.
export function refocus(d) {
    const first = d.querySelector('[autofocus]') || $$('input:not([type=hidden]):not([type=checkbox]), textarea, select', d).find((n) => !n.disabled && n.offsetParent !== null)
        || mainButton(d) || d
    // A long dialog opens at its top, even when what takes the keyboard sits at its end.
    first.focus({ preventScroll: true })
    d.scrollTop = 0
}

// `onEscape`: what Escape does in it before it closes it, as long as that answers true.
export function dialog(html, { onClose, onEscape, label } = {}) {
    const layer = $('.pg-layer')
    if (!layer.classList.contains('open')) returnTo = document.activeElement
    else if (layer._onClose) { const f = layer._onClose; layer._onClose = null; f() }
    layer.innerHTML = `<div class="dlg" role="dialog" aria-modal="true" tabindex="-1">${html}</div>`
    layer.classList.add('open')
    const d = layer.firstElementChild
    const h = d.querySelector('h5')
    if (h) { h.id = 'dlg-title'; d.setAttribute('aria-labelledby', 'dlg-title') } else if (label) d.setAttribute('aria-label', label)
    layer._onClose = onClose
    layer._onEscape = onEscape
    refocus(d)
    return d
}
// What takes the keyboard of the layer: the dialog, or the question over it.
const front = (layer) => layer.lastElementChild
export const DIALOG_DISMISS_SELECTORS = [
    '[data-cancel]',
    '[data-later]',
    '[data-no]',
    '[data-ssh-cancel]',
    '[data-act="update-cancel"]',
    '[data-dismiss]',
]

function isControlReachable(node) {
    if (!node || node.hidden || node.disabled) return false
    if (typeof node.closest === 'function' && node.closest('[hidden]')) return false
    if ('offsetParent' in node && node.offsetParent === null) return false
    return true
}

export function findDialogDismiss(d) {
    if (!d || typeof d.querySelectorAll !== 'function') return null
    for (const sel of DIALOG_DISMISS_SELECTORS) {
        for (const node of d.querySelectorAll(sel)) {
            if (isControlReachable(node)) return node
        }
    }
    return null
}

export function pulseDialogDismiss(d, { durationMs = 560 } = {}) {
    const btn = findDialogDismiss(d)
    if (!btn) return null
    if (typeof btn.scrollIntoView === 'function') btn.scrollIntoView({ block: 'nearest' })
    if (btn._dismissHintTimer) clearTimeout(btn._dismissHintTimer)
    btn.classList.remove('is-dismiss-hint')
    void btn.offsetWidth
    btn.classList.add('is-dismiss-hint')
    btn._dismissHintTimer = setTimeout(() => {
        btn.classList.remove('is-dismiss-hint')
        btn._dismissHintTimer = null
    }, durationMs)
    return btn
}

export const dialogOpen = () => {
    const layer = $('.pg-layer')
    return !!(layer && layer.classList.contains('open'))
}
export function closeDialog() {
    const layer = $('.pg-layer')
    if (!layer || !layer.classList.contains('open')) return false
    closeMenu()
    $$('.mcb-menu').forEach((n) => n.remove())
    layer.classList.remove('open'); layer.innerHTML = ''
    layer._onEscape = null
    if (layer._onClose) { const f = layer._onClose; layer._onClose = null; f() }
    giveBack(returnTo)
    returnTo = null
    return true
}
// Escape takes one layer: a step of the dialog, the question over it, or the dialog.
export const escapeDialog = () => dialogOpen() && ($('.pg-layer')._onEscape?.() || closeDialog())
// The dialog layer's own keys and clicks, wired once with the frame.
export function wireDialogs() {
    const layer = $('.pg-layer')
    let downOnScrim = false
    let hadMenuOnDown = false
    let menuAnchorOnDown = null
    addEventListener('mousedown', (e) => {
        if (!layer || !layer.classList.contains('open')) return
        if (e.target === layer) {
            hadMenuOnDown = menuOpen() || !!document.querySelector('.mcb-menu')
            menuAnchorOnDown = openMenu ? openMenu.anchor : null
        } else {
            hadMenuOnDown = false
            menuAnchorOnDown = null
        }
    }, true)
    layer.addEventListener('mousedown', (e) => {
        downOnScrim = e.target === layer
        if (!downOnScrim) return
        e.preventDefault()
        const d = front(layer)
        if (d && !d.contains(document.activeElement)) {
            if (menuAnchorOnDown && d.contains(menuAnchorOnDown) && !menuAnchorOnDown.disabled) menuAnchorOnDown.focus()
            else refocus(d)
        }
    })
    layer.addEventListener('click', (e) => {
        const shouldPulse = e.target === layer && downOnScrim && !hadMenuOnDown
        downOnScrim = false
        hadMenuOnDown = false
        menuAnchorOnDown = null
        if (shouldPulse) pulseDialogDismiss(front(layer))
    })
    layer.addEventListener('keydown', (e) => {
        const d = front(layer)
        if (!d || e.isComposing) return
        if (e.key === 'Tab') {
            const all = reachable(d)
            if (!all.length) { e.preventDefault(); return }
            const first = all[0], last = all[all.length - 1]
            if (!d.contains(document.activeElement)) { e.preventDefault(); first.focus() }
            else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
            return
        }
        if (e.key !== 'Enter' || e.shiftKey) return
        const t = e.target, tag = t.tagName
        const field = (tag === 'INPUT' && !['button', 'submit', 'file'].includes(t.type)) || tag === 'SELECT'
            || (tag === 'TEXTAREA' && (e.ctrlKey || e.metaKey))
        if (!field) return
        const main = mainButton(d)
        if (main) { e.preventDefault(); main.click() }
    })
    // a dialog whose content was replaced keeps the keyboard
    document.addEventListener('focusin', (e) => {
        const d = front(layer)
        if (layer.classList.contains('open') && d && !layer.contains(e.target) && !e.target.closest('.menu, .tip')) refocus(d)
    })
}

// A group of radio buttons (role="radiogroup" over role="radio" buttons) worked as radio
// buttons are: Tab reaches the chosen one (the first while none is chosen), the arrows move
// the choice, Home and End go to its ends. `pick(button)` is told each choice. `enter`: Enter
// on a radio is the dialog's main button with that choice. A dialog that begins with such a
// group gives its chosen radio `autofocus`, or the keyboard starts on the main button, where
// the arrows do nothing and Enter takes whatever was chosen first.
export function radios(group, pick, { enter = false } = {}) {
    const every = () => $$('[role="radio"]', group)
    const live = () => every().filter((b) => !b.hidden && !b.disabled)
    const stops = () => { const on = live().find((b) => b.getAttribute('aria-checked') === 'true') || live()[0]; every().forEach((b) => { b.tabIndex = b === on ? 0 : -1 }) }
    const choose = (b, focus) => {
        every().forEach((x) => { x.setAttribute('aria-checked', x === b); if (x.classList.contains('opt')) x.classList.toggle('on', x === b) })
        stops()
        if (focus) b.focus()
        pick(b)
    }
    group.addEventListener('click', (e) => { const b = e.target.closest('[role="radio"]'); if (b && group.contains(b)) choose(b, false) })
    group.addEventListener('keydown', (e) => {
        const b = e.target.closest('[role="radio"]'), list = live(), i = list.indexOf(b)
        if (i < 0) return
        const to = { ArrowDown: i + 1, ArrowRight: i + 1, ArrowUp: i - 1, ArrowLeft: i - 1, Home: 0, End: list.length - 1 }[e.key]
        if (to !== undefined) { e.preventDefault(); choose(list[(to + list.length) % list.length], true) }
        else if (e.key === 'Enter' && enter) {
            e.preventDefault()
            if (b.getAttribute('aria-checked') !== 'true') choose(b, false)
            const main = mainButton(group.closest('.dlg') || document)
            if (main) main.click()
        }
    })
    stops()
    return { stops, first: () => live()[0] }
}

const question = ({ title, text = '', yes, no, danger = false }) => `<h5>${esc(title)}</h5>${text ? `<p class="say">${esc(text)}</p>` : ''}`
    + `<div class="row"><span class="res"></span><button type="button" class="btn quiet" data-no${danger ? ' autofocus' : ''}>${esc(no || tt('取消', 'Cancel'))}</button>`
    + `<button type="button" class="btn${danger ? ' danger' : ''}" data-yes data-default${danger ? '' : ' autofocus'}>${esc(yes || tt('确定', 'OK'))}</button></div>`
// The same question over the dialog that is open, which is there again with the keyboard where it was.
export function confirmOver(asked) {
    const layer = $('.pg-layer'), under = front(layer), from = document.activeElement, before = layer._onEscape
    return new Promise((done) => {
        const over = el('div', 'dlg-over', `<div class="dlg" role="alertdialog" aria-modal="true" aria-label="${esc(asked.title)}" tabindex="-1">${question(asked)}</div>`)
        const answer = (value) => {
            over.remove()
            under.inert = false
            layer._onEscape = before
            if (under.contains(from)) from.focus({ preventScroll: true })
            done(value)
            return true
        }
        under.inert = true
        layer.append(over)
        layer._onEscape = () => answer(false)
        over.querySelector('[data-no]').onclick = () => answer(false)
        over.querySelector('[data-yes]').onclick = () => answer(true)
        refocus(over.firstElementChild)
    })
}
// "Are you sure": true for yes. What cannot be undone starts on Cancel.
export function confirm(asked) {
    return new Promise((done) => {
        let answer = false
        const d = dialog(question(asked), { onClose: () => done(answer) })
        d.querySelector('[data-no]').onclick = closeDialog
        d.querySelector('[data-yes]').onclick = () => { answer = true; closeDialog() }
    })
}
// One line of text: the text, or null when cancelled.
export function ask({ title, label = '', value = '', yes, note = '', placeholder = '' }) {
    return new Promise((done) => {
        let answer = null
        const d = dialog(`<h5>${esc(title)}</h5><label><span>${esc(label)}</span><input class="field" value="${esc(value)}" placeholder="${esc(placeholder)}"></label>`
            + (note ? `<p class="note">${esc(note)}</p>` : '')
            + `<div class="row"><span class="res"></span><button type="button" class="btn quiet" data-no>${esc(tt('取消', 'Cancel'))}</button><button type="button" class="btn" data-yes data-default>${esc(yes || tt('保存', 'Save'))}</button></div>`,
        { onClose: () => done(answer) })
        const input = d.querySelector('input')
        input.select()
        d.querySelector('[data-no]').onclick = closeDialog
        d.querySelector('[data-yes]').onclick = () => { answer = input.value.trim(); closeDialog() }
    })
}

// ── menus ──
// items: {label, sub, icon, keys, key, right, checked, danger, disabled, run} | {head: text} | '-'. `key`: the key that does the same (`rowMenus`).
// `stays`: the menu stays open, and shows what became of it with `node.updateItems(items)`.
// `filter`: a placeholder; the menu then starts with a field that narrows the items as you type.
let openMenu = null
export function closeMenu(refocusAnchor = false) {
    if (!openMenu) return false
    const { node, anchor, off, onClose, preserveFocus } = openMenu
    openMenu = null
    off(); node.remove()
    if (anchor) anchor.setAttribute('aria-expanded', 'false')
    if (refocusAnchor && !preserveFocus && anchor && document.contains(anchor)) anchor.focus()
    if (onClose) onClose()
    return true
}
export const menuOpen = () => !!openMenu
export function menu(anchor, items, { side = 'bottom', align = 'start', filter = '', label = '', cls = '', footer = null, onClose, onFilter = null, minWidth = 0, point, preserveFocus = !!point && !filter } = {}) {
    if (openMenu && anchor && openMenu.anchor === anchor && !point) { closeMenu(true); return null }
    closeMenu()
    const node = el('div', 'menu' + (cls ? ' ' + cls : ''))
    node.setAttribute('role', 'menu')
    if (label) node.setAttribute('aria-label', label)
    if (minWidth) node.style.minWidth = `${Math.round(minWidth)}px`
    let rows = items.filter(Boolean)
    const footRows = (footer || []).filter(Boolean)
    const renderRow = (it, i, inFoot = false) => {
        if (it === '-') return '<hr>'
        if (it.head !== undefined) return `<div class="mh"><span>${esc(it.head)}</span>${it.badge ? `<em>${esc(it.badge)}</em>` : ''}</div>`
        if (it.note !== undefined) return `<div class="mn">${esc(it.note)}</div>`
        const role = it.checked === undefined ? 'menuitem' : 'menuitemradio'
        const grp = it.group ? ` data-grp="${esc(it.group.toLowerCase())}"` : ''
        return `<button type="button" role="${role}"${it.checked === undefined ? '' : ` aria-checked="${it.checked ? 'true' : 'false'}"`} tabindex="-1" data-i="${i}"${inFoot ? ' data-foot="1"' : ''}${grp} class="mi${it.checked ? ' on' : ''}${it.danger ? ' danger' : ''}"${it.disabled ? ' disabled' : ''}>`
            + `<span class="mk">${it.checked ? icon('check', 14) : it.icon ? icon(it.icon, 14) : ''}</span>`
            + (it.avatarHtml ? `<span class="ma">${it.avatarHtml}</span>` : '')
            + `<span class="ml"><b>${esc(it.label)}</b>${it.sub ? `<small>${esc(it.sub)}</small>` : ''}</span>`
            + (it.right ? `<span class="mr">${esc(it.right)}</span>` : '') + (it.keys || it.key ? `<kbd>${esc(it.keys || keyLabel(it.key))}</kbd>` : '') + `</button>`
    }
    const renderBody = () => {
        let curGroup = ''
        return rows.map((it, i) => {
            if (it && it.head !== undefined) curGroup = `${it.head} ${it.badge || ''}`.trim()
            return renderRow(it && typeof it === 'object' && it.head === undefined && it.note === undefined ? { ...it, group: it.group || curGroup } : it, i, false)
        }).join('')
    }
    node.innerHTML = (filter ? `<div class="mf-wrap">${icon('search', 13)}<input class="mf" type="text" placeholder="${esc(filter)}" aria-label="${esc(filter)}"></div>` : '')
        + `<div class="ms">${renderBody()}</div>`
        + (footRows.length ? `<div class="mfoot">${footRows.map((it, i) => renderRow(it, i, true)).join('')}</div>` : '')
    ;(overlayHost() || document.body).append(node)
    const position = () => {
        const r = point ? { left: point.x, right: point.x, top: point.y, bottom: point.y } : anchor.getBoundingClientRect()
        const w = node.offsetWidth, h = node.offsetHeight
        const gap = point ? 2 : 4
        let left = align === 'end' ? r.right - w : (point && r.left + w > innerWidth - 6 ? r.left - w : r.left)
        left = Math.max(6, Math.min(innerWidth - w - 6, left))
        const below = side === 'bottom' ? r.bottom + gap + h <= innerHeight || r.top < innerHeight / 2 : r.top - gap - h < 0
        node.style.left = left + 'px'
        if (below) { node.style.top = (r.bottom + gap) + 'px'; node.style.bottom = ''; node.style.maxHeight = Math.max(120, innerHeight - r.bottom - 10) + 'px' }
        else { node.style.bottom = (innerHeight - r.top + gap) + 'px'; node.style.top = ''; node.style.maxHeight = Math.max(120, r.top - 10) + 'px' }
    }
    position()
    const shown = () => $$('.mi:not([disabled])', node).filter((b) => !b.hidden)
    const move = (step, from = document.activeElement) => {
        const all = shown(); if (!all.length) return
        const at = all.indexOf(from)
        all[at < 0 ? (step > 0 ? 0 : all.length - 1) : (at + step + all.length) % all.length].focus()
    }
    const choose = (b) => {
        const it = b.dataset.foot ? footRows[+b.dataset.i] : rows[+b.dataset.i]
        if (!it?.stays) closeMenu(true)
        if (it && it.run) it.run()
    }
    node.addEventListener('mousedown', (e) => { if (!e.target.closest('.mf')) e.preventDefault() })
    node.addEventListener('click', (e) => { const b = e.target.closest('.mi'); if (b && !b.disabled) choose(b) })
    node.addEventListener('mousemove', (e) => { const b = e.target.closest('.mi'); if (!preserveFocus && b && !b.disabled && document.activeElement !== b && document.activeElement.tagName !== 'INPUT') b.focus() })
    const field = node.querySelector('.mf')
    const applyFilter = () => {
        if (!field) return
        const q = field.value.trim().toLowerCase()
        const body = node.querySelector('.ms')
        let matches = 0
        $$('.mi', body).forEach((b) => {
            const hay = `${b.textContent} ${b.dataset.grp || ''}`.toLowerCase()
            const hide = !!q && !hay.includes(q)
            b.hidden = hide
            if (!hide) matches++
        })
        $$('.mh', body).forEach((head) => {
            let n = head.nextElementSibling, any = false
            while (n && !n.matches('.mh')) { if (n.matches('.mi') && !n.hidden) any = true; n = n.nextElementSibling }
            head.hidden = !any
        })
        $$('hr', body).forEach((hr) => { hr.hidden = !!q })
        let emptyEl = body.querySelector('.mempty')
        if (q && !matches) {
            if (!emptyEl) { emptyEl = el('div', 'mempty', esc(tt('没有找到', 'Nothing found'))); body.append(emptyEl) }
        } else if (emptyEl) emptyEl.remove()
    }
    node.updateItems = (nextItems) => {
        if (!node.isConnected) return
        rows = nextItems.filter(Boolean)
        const body = node.querySelector('.ms')
        const scroll = body.scrollTop, at = body.contains(document.activeElement) ? document.activeElement.dataset.i : null
        body.innerHTML = renderBody()
        if (at !== null) (body.querySelector(`[data-i="${at}"]:not([disabled])`) || node).focus({ preventScroll: true })
        applyFilter()
        body.scrollTop = scroll
        position()
    }
    node.addEventListener('keydown', (e) => {
        if (e.isComposing) return
        if (e.key === 'ArrowDown') { e.preventDefault(); move(1) }
        else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1) }
        else if (e.key === 'Home' && e.target !== field) { e.preventDefault(); move(1, null) }
        else if (e.key === 'End' && e.target !== field) { e.preventDefault(); move(-1, null) }
        else if (e.key === 'Tab') { e.preventDefault(); closeMenu(true) }
        else if (e.key === 'Enter' && e.target === field) { e.preventDefault(); const first = shown()[0]; if (first) choose(first) }
        else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && e.target !== field) {
            // a letter: into the filter when there is one, else to the next item that starts with it
            if (field) { if (e.key !== ' ') field.focus(); return }
            const next = shown().find((b) => b.querySelector('b').textContent.trim().toLowerCase().startsWith(e.key.toLowerCase()) && b !== document.activeElement)
            if (next) next.focus()
        }
    })
    if (field) field.addEventListener('input', () => { applyFilter(); if (onFilter) onFilter(field.value) })
    node.query = () => (field ? field.value : '')
    const outside = (e) => { if (!node.contains(e.target) && !(anchor && anchor.contains(e.target))) closeMenu() }
    const onScroll = (e) => {
        if (e.target && e.target !== globalThis.window && node.contains(e.target)) return
        if (scrollAffectsTarget(e.target, anchor)) closeMenu()
    }
    const onWheel = (e) => { if (!node.contains(e.target)) closeMenu() }
    const onDocKey = (e) => {
        if (e.isComposing) return
        const named = e.target === field ? -1 : rows.findIndex((it) => it.key && it.key === combo(e) && !it.disabled)
        if (named >= 0) { e.preventDefault(); e.stopPropagation(); return choose($(`.ms [data-i="${named}"]`, node)) }
        if (!preserveFocus || node.contains(document.activeElement)) return
        if (e.key === 'ArrowDown') { e.preventDefault(); move(1, null) }
        else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1, null) }
    }
    const gone = () => closeMenu()
    document.addEventListener('mousedown', outside, true)
    document.addEventListener('scroll', onScroll, true)
    if (!anchor) document.addEventListener('wheel', onWheel, true)
    document.addEventListener('keydown', onDocKey, true)
    addEventListener('resize', gone); addEventListener('blur', gone)
    if (anchor) { anchor.setAttribute('aria-haspopup', 'menu'); anchor.setAttribute('aria-expanded', 'true') }
    openMenu = { node, anchor, onClose, preserveFocus, off: () => { document.removeEventListener('mousedown', outside, true); document.removeEventListener('scroll', onScroll, true); if (!anchor) document.removeEventListener('wheel', onWheel, true); document.removeEventListener('keydown', onDocKey, true); removeEventListener('resize', gone); removeEventListener('blur', gone) } }
    if (field) field.focus()
    else if (!preserveFocus) (node.querySelector('.mi[aria-checked="true"]:not([disabled])') || shown()[0] || node).focus()
    return node
}

// What can be done with each row of a list: `itemsOf(row)`, the items of its menu, under the right button and under the menu key (or Shift+F10) where
// the keyboard is, and at once under the keys that items name (`key`), F2 and Delete, on the row that has the keyboard.
export function rowMenus(root, selector, itemsOf) {
    const rowAt = (e) => { const row = e.target.closest?.(selector); return row && root.contains(row) ? row : null }
    root.addEventListener('contextmenu', (e) => {
        const row = !e.defaultPrevented && rowAt(e), items = row && itemsOf(row)
        if (!items?.length) return
        e.preventDefault()
        const at = document.activeElement
        menu(row.contains(at) ? at : row, items, e.pointerType ? { point: { x: e.clientX, y: e.clientY } } : {})
    })
    root.addEventListener('keydown', (e) => {
        if (e.isComposing || e.defaultPrevented || e.target.matches('input, textarea, [contenteditable]')) return
        const pressed = combo(e), row = ['f2', 'delete'].includes(pressed) && rowAt(e)
        const item = row && itemsOf(row)?.find((one) => one.key === pressed && !one.disabled)
        if (!item) return
        e.preventDefault()
        item.run()
    })
}

// Unified themed select trigger & controller built on menu() + overlayHost() so dialogs and
// settings never fall back to OS-native <select> popups.
export function selectTriggerHtml({ label = '', value = '', attrs = '', cls = '', placeholder = '', disabled = false, inputName = '' } = {}) {
    const shown = label || placeholder || ''
    const hiddenInput = inputName ? `<input type="hidden" name="${esc(inputName)}" value="${esc(value)}">` : ''
    return `<button type="button" class="select-btn${cls ? ' ' + cls : ''}" aria-haspopup="menu" aria-expanded="false" data-value="${esc(value)}"${inputName ? ` data-input-name="${esc(inputName)}"` : ''}${disabled ? ' disabled' : ''}${attrs ? ' ' + attrs : ''}><span class="sb-label">${esc(shown)}</span>${icon('down', 12)}</button>${hiddenInput}`
}

export function wireSelect(btn, {
    options = [],
    value,
    placeholder = '',
    filter = '',
    align = 'start',
    side = 'bottom',
    label = '',
    cls = 'select-menu',
    onChange = null,
} = {}) {
    let opts = Array.isArray(options) ? options.slice() : []
    const isChoice = (o) => o && typeof o === 'object' && o !== '-' && o.head === undefined && o.note === undefined
    const choices = () => opts.filter(isChoice)
    const find = (v) => choices().find((o) => String(o.value) === String(v))
    let cur = value !== undefined ? String(value) : String((btn && btn.dataset && btn.dataset.value) || '')
    const sync = () => {
        if (!btn) return
        const hit = find(cur)
        if (btn.dataset) btn.dataset.value = cur
        const lbl = typeof btn.querySelector === 'function' ? btn.querySelector('.sb-label') : null
        if (lbl) lbl.textContent = hit ? hit.label : (cur || placeholder || '')
        const inputName = btn.dataset && btn.dataset.inputName
        const parent = btn.parentElement || btn.parentNode
        if (inputName && parent && typeof parent.querySelector === 'function') {
            const hidden = parent.querySelector(`input[type="hidden"][name="${inputName}"]`)
            if (hidden) hidden.value = cur
        }
    }
    const emitChange = (val, prev, opt) => {
        if (onChange) onChange(val, prev, opt)
        if (btn && typeof btn.onchange === 'function') btn.onchange({ target: btn, value: val })
    }
    const open = () => {
        if (!btn || btn.disabled) return null
        const items = opts.map((o) => {
            if (o === '-' || o.head !== undefined || o.note !== undefined) return o
            const val = String(o.value)
            return {
                label: o.label,
                sub: o.sub || '',
                right: o.right || '',
                icon: o.icon || '',
                disabled: !!o.disabled,
                checked: val === cur,
                run: () => {
                    if (val === cur) return
                    const prev = cur
                    cur = val
                    sync()
                    emitChange(val, prev, o)
                },
            }
        })
        return menu(btn, items, {
            side,
            align,
            filter,
            label: label || (typeof btn.getAttribute === 'function' ? btn.getAttribute('aria-label') : '') || '',
            cls,
            minWidth: Math.max(btn.offsetWidth || 0, 170),
        })
    }
    const ctrl = {
        get value() { return cur },
        get selected() { return find(cur) || null },
        setValue(next, { silent = false } = {}) {
            const val = String(next ?? '')
            const prev = cur
            cur = val
            sync()
            if (!silent && val !== prev) emitChange(val, prev, find(val) || null)
        },
        setOptions(next, nextValue = undefined) {
            opts = Array.isArray(next) ? next.slice() : []
            if (nextValue !== undefined) cur = String(nextValue ?? '')
            else if (!find(cur) && choices().length) cur = String(choices()[0].value)
            sync()
        },
        setDisabled(dis) { if (btn) btn.disabled = !!dis },
        open,
    }
    if (btn) {
        btn.onclick = open
        btn._select = ctrl
        Object.defineProperty(btn, 'value', {
            configurable: true,
            enumerable: true,
            get: () => cur,
            set: (next) => ctrl.setValue(next, { silent: true }),
        })
    }
    sync()
    return ctrl
}

// ── feedback ──
// What goes by itself is over the page for a moment. What stays until it is closed has a row of its own at the end of the
// window, and every page is that much lower: it covers nothing.
function toasts(stays) {
    const host = (stays ? $('.app') : overlayHost()) || document.body, cls = stays ? 'notices' : 'toasts'
    let box = typeof host.querySelector === 'function' ? host.querySelector(`:scope > .${cls}`) : null
    if (!box) { box = el('div', cls); box.setAttribute('aria-live', 'polite'); host.append(box) }
    return box
}
// A conversation that is at its end stays there when it is given more or less room. `atEnd()`: whether it was, before.
export function keepEnd(feed, atEnd) {
    if (typeof ResizeObserver === 'function') new ResizeObserver(() => { if (atEnd()) feed.scrollTop = feed.scrollHeight }).observe(feed)
}
// `action`: {label, keys, run, keepOpen?, disabled?}: one thing to do about what was just said
// ("Saved" with Undo). Such a toast stays longer, and a newer one with an action takes the place
// of the one before. When `persistent: true` (or `timeout === 0`), the toast stays until closed
// and returns a handle `{ element, update(next), close() }` for in-place transitions.
export function toast(text, opts = {}) {
    if (!text) return null
    const state = {
        text,
        error: !!opts.error,
        fix: opts.fix || '',
        iconName: opts.iconName || '',
        tone: opts.tone || '',
        action: opts.action || null,
        secondaryAction: opts.secondaryAction || null,
        persistent: !!opts.persistent || opts.timeout === 0,
        timeout: opts.timeout,
        id: opts.id || '',
        onClose: opts.onClose || null,
    }
    if (state.id) {
        const escaped = typeof CSS !== 'undefined' && typeof CSS.escape === 'function' ? CSS.escape(state.id) : state.id
        $$(`.toast[data-toast-id="${escaped}"]`).forEach((old) => old.remove())
    } else if (state.action && !state.persistent) {
        $$('.toast.has-act:not(.persistent)').forEach((old) => old.remove())
    }
    const t = el('div', 'toast')
    if (state.id) t.dataset.toastId = state.id
    let timer = null
    let closed = false

    const close = () => {
        if (closed) return
        closed = true
        clearTimeout(timer)
        t.remove()
        if (typeof state.onClose === 'function') state.onClose()
    }

    const render = () => {
        const hasActs = !!(state.action || state.secondaryAction)
        const classes = ['toast']
        if (state.error) classes.push('error')
        if (hasActs) classes.push('has-act')
        if (state.persistent) classes.push('persistent')
        if (state.tone) classes.push(`tone-${state.tone}`)
        t.className = classes.join(' ')
        if (state.error) t.setAttribute('role', 'alert')
        else t.removeAttribute('role')

        t.innerHTML = (state.iconName ? `<span class="toast-ic">${icon(state.iconName, 14)}</span>` : '')
            + `<span class="toast-body"><span>${esc(state.text)}</span>${state.fix ? `<small>${esc(state.fix)}</small>` : ''}</span>`

        if (hasActs) {
            const acts = el('span', 'toast-acts')
            if (state.action) {
                const b = el('button', state.persistent ? 'ta ta-primary' : 'ta', esc(state.action.label) + (state.action.keys ? `<kbd>${esc(state.action.keys)}</kbd>` : ''))
                b.type = 'button'
                if (state.action.disabled) b.disabled = true
                b.onclick = () => {
                    if (!state.action.keepOpen) close()
                    if (typeof state.action.run === 'function') state.action.run()
                }
                acts.append(b)
            }
            if (state.secondaryAction) {
                const s = el('button', 'ta ta-sec', esc(state.secondaryAction.label))
                s.type = 'button'
                if (state.secondaryAction.disabled) s.disabled = true
                s.onclick = () => {
                    if (!state.secondaryAction.keepOpen) close()
                    if (typeof state.secondaryAction.run === 'function') state.secondaryAction.run()
                }
                acts.append(s)
            }
            t.append(acts)
        }

        clearTimeout(timer)
        if (!state.persistent) {
            const ms = typeof state.timeout === 'number' && state.timeout > 0
                ? state.timeout
                : state.error ? 7000 : hasActs ? 8000 : 3200
            timer = setTimeout(close, ms)
            t.style.animationDuration = `${ms}ms`
        }
    }

    render()
    const box = toasts(state.persistent)
    if (!state.persistent) { // over the field in which something is written, not on it
        const field = $$('.pg-compose, .tk-compose').find((one) => one.getClientRects?.().length)
        box.style.bottom = field ? `${innerHeight - field.getBoundingClientRect().top + 12}px` : ''
    }
    box.append(t)

    return {
        element: t,
        close,
        update(next = {}) {
            if (closed) return
            if (next.text !== undefined) state.text = next.text
            if (next.error !== undefined) state.error = !!next.error
            if (next.fix !== undefined) state.fix = next.fix || ''
            if (next.iconName !== undefined) state.iconName = next.iconName || ''
            if (next.tone !== undefined) state.tone = next.tone || ''
            if ('action' in next) state.action = next.action
            if ('secondaryAction' in next) state.secondaryAction = next.secondaryAction
            if (next.persistent !== undefined) state.persistent = !!next.persistent
            if (next.timeout !== undefined) {
                state.timeout = next.timeout
                if (next.timeout > 0 && next.persistent === undefined) state.persistent = false
            }
            if ('onClose' in next) state.onClose = next.onClose
            render()
        },
    }
}
// A failed request (api.js post()) as a toast: the reason, and what to do about it.
export function said(r, fallback = '') {
    toast((r && r.error) || fallback || tt('操作失败', 'Action failed'), { error: true, fix: (r && r.fix) || '' })
}
// Beside a control that was just changed: "Saved", or why it was not.
export function flash(holder, text, { error = false, fix = '' } = {}) {
    if (!holder) return
    const old = holder.querySelector(':scope > .flash')
    if (old) old.remove()
    const n = el('span', 'flash' + (error ? ' error' : ''), esc(text) + (fix ? `<small>${esc(fix)}</small>` : ''))
    n.setAttribute('role', error ? 'alert' : 'status')
    holder.append(n)
    if (!error) setTimeout(() => n.remove(), 2400)
}
export async function copy(text, what = '') {
    try {
        await navigator.clipboard.writeText(text)
    } catch {
        // no clipboard permission (a plain http page elsewhere than this computer): the old way
        const area = el('textarea'); area.value = text; area.style.position = 'fixed'; area.style.opacity = '0'
        document.body.append(area); area.select()
        let ok = false
        try { ok = document.execCommand('copy') } catch { ok = false }
        area.remove()
        if (!ok) { toast(tt('复制失败', 'Failed to copy to clipboard'), { error: true }); return false }
    }
    toast(what || tt('已复制', 'Copied'))
    return true
}
export async function copyImage(src) {
    if (!src || !navigator.clipboard || typeof navigator.clipboard.write !== 'function' || typeof ClipboardItem === 'undefined') {
        toast(tt('当前环境不支持复制图片', 'Image copy is not supported here'), { error: true })
        return false
    }
    try {
        const resp = await fetch(src)
        let blob = await resp.blob()
        if (blob.type !== 'image/png' && typeof createImageBitmap === 'function') {
            const bmp = await createImageBitmap(blob)
            const canvas = document.createElement('canvas')
            canvas.width = bmp.width; canvas.height = bmp.height
            const ctx = canvas.getContext('2d')
            ctx.drawImage(bmp, 0, 0)
            blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/png'))
        }
        await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
        toast(tt('图片已复制', 'Image copied'))
        return true
    } catch {
        toast(tt('复制图片失败', 'Failed to copy image'), { error: true })
        return false
    }
}

// Where to is asked, as every other program does; a window that cannot ask has its own way with a download.
export async function saveAs(src, name) {
    const download = () => {
        const a = el('a')
        a.href = src; a.download = name; a.rel = 'noopener noreferrer'; a.hidden = true
        document.body.append(a); a.click(); a.remove()
    }
    if (typeof window.showSaveFilePicker !== 'function') return download()
    let to
    try { to = await window.showSaveFilePicker({ suggestedName: name }) } catch (e) { return e.name === 'AbortError' ? undefined : download() }
    try {
        const got = await fetch(src)
        if (!got.ok) throw new Error(`HTTP ${got.status}`)
        await got.body.pipeTo(await to.createWritable())
        toast(tt('已保存', 'Saved'))
    } catch (e) { toast(tt('保存失败', 'Could not save'), { error: true, fix: e.message }) }
}

// ── lists: a row is what it is (a title and a line under it), its marks, and what can be done with it ──
export function row({ title, sub = '', marks = '', actions = '', cls = '', attrs = '', more = '' }) {
    return `<div class="li${cls ? ' ' + cls : ''}"${attrs ? ' ' + attrs : ''}><div class="lm"><b>${title}</b>${sub ? `<small>${sub}</small>` : ''}</div>`
        + `${marks ? `<div class="lk">${marks}</div>` : ''}${actions ? `<div class="la">${actions}</div>` : ''}${more}</div>`
}
export const mark = (text, kind = 'none') => `<span class="ev ev-${kind}">${esc(text)}</span>`
// a small button of a row; `more`: further data- attributes
// The heading of what another page has too: it leads there.
export const pageHead = (page) => `<div class="lg"><button type="button" data-act="settings-jump" data-arg="${esc(page)}">${esc(sectionName(page))}${icon('right', 12)}</button></div>`
export function act(label, action, arg = '', { danger = false, glyph = '', more = '' } = {}) {
    return `<button type="button" class="lb${danger ? ' danger' : ''}" data-act="${esc(action)}" data-arg="${esc(arg)}"${more ? ' ' + more : ''}>${glyph ? icon(glyph, 14) : ''}${esc(label)}</button>`
}
