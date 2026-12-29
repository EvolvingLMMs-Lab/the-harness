// Regression tests for ui.js menu() and tips() scroll dismissal scoping.
// Guards against background/unrelated container scrolls (e.g. chat feed auto-scrolling on
// live log updates) dismissing open menus or tooltips while preserving close-on-scroll when
// the anchor's own scroll container or document scrolls.
import test from 'node:test'
import assert from 'node:assert/strict'

if (!globalThis.location) globalThis.location = { search: '', origin: 'http://localhost' }
if (!globalThis.navigator) Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true })

// Minimal DOM + event target harness sufficient for ui.js menu() and tips().
class FakeElement {
    constructor(tag = 'div') {
        this.tagName = tag.toUpperCase()
        this.className = ''
        this.children = []
        this.parentNode = null
        this.textContent = ''
        this.attrs = new Map()
        this.dataset = {}
        this.style = {}
        this.listeners = new Map()
        this.offsetWidth = 160
        this.offsetHeight = 120
        this.hidden = false
        this.disabled = false
        this._innerHTML = ''
        this.classList = {
            add: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.add(c))
                this.className = [...cur].join(' ')
            },
            remove: (...cls) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                cls.forEach((c) => cur.delete(c))
                this.className = [...cur].join(' ')
            },
            toggle: (c, force) => {
                const cur = new Set(this.className.split(/\s+/).filter(Boolean))
                const on = force === undefined ? !cur.has(c) : !!force
                if (on) cur.add(c); else cur.delete(c)
                this.className = [...cur].join(' ')
                return on
            },
            contains: (c) => this.className.split(/\s+/).includes(c),
        }
    }
    get firstElementChild() { return this.children[0] || null }
    get lastElementChild() { return this.children.at(-1) || null }
    get parentElement() { return this.parentNode }
    get isConnected() {
        let cur = this
        while (cur) {
            if (cur === doc.body || cur === doc.documentElement) return true
            cur = cur.parentNode
        }
        return false
    }
    get innerHTML() { return this._innerHTML }
    set innerHTML(v) {
        this._innerHTML = String(v)
        // Minimal structural child for menu body `.ms` so scroll-inside-menu tests work.
        this.children = []
        if (this._innerHTML.includes('class="ms"')) {
            const ms = new FakeElement('div')
            ms.className = 'ms'
            ms.parentNode = this
            this.children.push(ms)
        }
        if (this._innerHTML.includes('class="pal-list"')) {
            const inp = new FakeElement('input')
            inp.value = ''
            inp.parentNode = this
            const palList = new FakeElement('div')
            palList.className = 'pal-list'
            palList.parentNode = this
            this.children.push(inp, palList)
        }
    }
    append(...nodes) {
        for (const n of nodes) {
            if (!n) continue
            n.parentNode = this
            this.children.push(n)
        }
    }
    remove() {
        if (!this.parentNode) return
        const idx = this.parentNode.children.indexOf(this)
        if (idx >= 0) this.parentNode.children.splice(idx, 1)
        this.parentNode = null
    }
    contains(other) {
        let cur = other
        while (cur) {
            if (cur === this) return true
            cur = cur.parentNode
        }
        return false
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)) }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null }
    removeAttribute(k) { this.attrs.delete(k) }
    getBoundingClientRect() { return { left: 12, right: 112, top: 400, bottom: 432, width: 100, height: 32 } }
    focus() { doc.activeElement = this }
    matches(sel) {
        sel = sel.trim()
        if (sel === ':focus-visible') return !!this._focusVisible
        if (sel === '[data-tip]') return !!this.dataset.tip
        if (sel.startsWith('.')) return this.classList.contains(sel.slice(1))
        const attrMatch = sel.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]$/)
        if (attrMatch) {
            const [, k, val] = attrMatch
            if (k === 'hidden') return !!this.hidden || this.attrs.has('hidden')
            if (!this.attrs.has(k)) return false
            return val === undefined ? true : this.attrs.get(k) === val
        }
        return false
    }
    closest(sel) {
        const parts = sel.split(',').map((s) => s.trim()).filter(Boolean)
        let cur = this
        while (cur) {
            if (cur.matches && parts.some((p) => cur.matches(p))) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelector(sel) {
        if (sel === '.ms') return this.children.find((c) => c.className === 'ms') || null
        if (sel === 'input') return this.children.find((c) => c.tagName === 'INPUT') || null
        if (sel === '.pal-list') return this.children.find((c) => c.className === 'pal-list') || null
        if (sel === '.sb-label') return this.children.find((c) => c.className === 'sb-label') || null
        const hidMatch = sel.match(/^input\[type="hidden"\]\[name="([^"]+)"\]$/)
        if (hidMatch) {
            return this.children.find((c) => c.tagName === 'INPUT' && c.attrs.get('type') === 'hidden' && c.attrs.get('name') === hidMatch[1]) || null
        }
        return this.querySelectorAll(sel)[0] || null
    }
    querySelectorAll(sel) {
        const parts = String(sel || '').split(',').map((s) => s.trim()).filter(Boolean)
        const out = []
        const walk = (node) => {
            for (const c of node.children) {
                if (parts.some((p) => c.matches(p))) out.push(c)
                walk(c)
            }
        }
        walk(this)
        return out
    }
    addEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        if (!this.listeners.has(key)) this.listeners.set(key, new Set())
        this.listeners.get(key).add(fn)
    }
    removeEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        this.listeners.get(key)?.delete(fn)
    }
    dispatch(type, event = {}, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        const handlers = [...(this.listeners.get(key) || [])]
        for (const fn of handlers) fn({ target: this, preventDefault() {}, ...event })
    }
}

const winListeners = new Map()
const docListeners = new Map()
const doc = {
    documentElement: new FakeElement('html'),
    body: new FakeElement('body'),
    activeElement: null,
    createElement: (tag) => new FakeElement(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    contains: (node) => !!(node && (node === doc.documentElement || node === doc.body || doc.body.contains(node))),
    addEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        if (!docListeners.has(key)) docListeners.set(key, new Set())
        docListeners.get(key).add(fn)
    },
    removeEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        docListeners.get(key)?.delete(fn)
    },
    dispatch(type, event = {}, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        const handlers = [...(docListeners.get(key) || [])]
        for (const fn of handlers) fn({ target: doc, preventDefault() {}, ...event })
    },
}
doc.documentElement.append(doc.body)

const win = {
    innerWidth: 1280,
    innerHeight: 800,
    addEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        if (!winListeners.has(key)) winListeners.set(key, new Set())
        winListeners.get(key).add(fn)
    },
    removeEventListener(type, fn, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        winListeners.get(key)?.delete(fn)
    },
    dispatch(type, event = {}, capture = false) {
        const key = `${type}:${capture ? 1 : 0}`
        const handlers = [...(winListeners.get(key) || [])]
        for (const fn of handlers) fn({ target: win, preventDefault() {}, ...event })
    },
}

globalThis.document = doc
globalThis.window = win
globalThis.innerWidth = win.innerWidth
globalThis.innerHeight = win.innerHeight
globalThis.addEventListener = win.addEventListener.bind(win)
globalThis.removeEventListener = win.removeEventListener.bind(win)

const { menu, closeMenu, menuOpen, scrollAffectsTarget, tips, rectsIntersect, hasOpenOverlay, hasOverlayOccluding, MODAL_OVERLAY_SELECTOR, FLOATING_OVERLAY_SELECTOR, selectTriggerHtml, wireSelect, closeDialog, dialogOpen, wireDialogs, findDialogDismiss, pulseDialogDismiss } = await import('./ui.js')
const { openPalette, closePalette, paletteOpen } = await import('./palette.js')

function buildShellFixture() {
    doc.body.children = []
    const sidebar = new FakeElement('aside')
    const chatList = new FakeElement('nav')
    const chatMoreBtn = new FakeElement('button')
    chatList.append(chatMoreBtn)
    const foot = new FakeElement('div')
    const idBtn = new FakeElement('button')
    idBtn.dataset.tip = 'Switch Ghost Bot'
    idBtn._focusVisible = true
    foot.append(idBtn)
    sidebar.append(chatList, foot)

    const feed = new FakeElement('div')
    const thinkingBox = new FakeElement('div')
    feed.append(thinkingBox)

    doc.body.append(sidebar, feed)
    return { sidebar, chatList, chatMoreBtn, foot, idBtn, feed, thinkingBox }
}

test('scrollAffectsTarget only returns true for root or ancestors of anchor', () => {
    const { chatList, chatMoreBtn, idBtn, feed, thinkingBox } = buildShellFixture()

    assert.equal(scrollAffectsTarget(feed, idBtn), false)
    assert.equal(scrollAffectsTarget(thinkingBox, idBtn), false)
    assert.equal(scrollAffectsTarget(chatList, idBtn), false)
    assert.equal(scrollAffectsTarget(feed, chatMoreBtn), false)

    assert.equal(scrollAffectsTarget(chatList, chatMoreBtn), true)
    assert.equal(scrollAffectsTarget(doc, idBtn), true)
    assert.equal(scrollAffectsTarget(win, idBtn), true)
    assert.equal(scrollAffectsTarget(doc.documentElement, idBtn), true)
    assert.equal(scrollAffectsTarget(doc.body, idBtn), true)

    // Point-anchored menu (no anchor) is not dismissed by arbitrary scroll events.
    assert.equal(scrollAffectsTarget(feed, null), false)
    assert.equal(scrollAffectsTarget(doc, null), false)
})

test('anchored menu stays open when unrelated chat feed or thinking box auto-scrolls', () => {
    const { idBtn, chatList, feed, thinkingBox } = buildShellFixture()
    closeMenu()

    const node = menu(idBtn, [{ label: 'gemini', checked: true }, { label: 'claude' }], { side: 'top' })
    assert.ok(node)
    assert.equal(menuOpen(), true)

    // Chat log auto-scrolls `.pg-feed` and `.thinking .tx` -> must NOT close the sidebar footer menu.
    doc.dispatch('scroll', { target: feed }, true)
    assert.equal(menuOpen(), true)
    doc.dispatch('scroll', { target: thinkingBox }, true)
    assert.equal(menuOpen(), true)

    // Sibling sidebar chat list scrolling does not move footer button -> must NOT close.
    doc.dispatch('scroll', { target: chatList }, true)
    assert.equal(menuOpen(), true)

    // Scrolling inside the menu itself -> must NOT close.
    const ms = node.querySelector('.ms')
    doc.dispatch('scroll', { target: ms }, true)
    assert.equal(menuOpen(), true)

    // Document-level scroll -> DOES close.
    doc.dispatch('scroll', { target: doc }, true)
    assert.equal(menuOpen(), false)
})

test('anchored menu closes when its own scrollable ancestor scrolls', () => {
    const { chatList, chatMoreBtn, feed } = buildShellFixture()
    closeMenu()

    menu(chatMoreBtn, [{ label: 'Rename' }, { label: 'Delete', danger: true }])
    assert.equal(menuOpen(), true)

    // Unrelated chat feed auto-scroll -> stays open.
    doc.dispatch('scroll', { target: feed }, true)
    assert.equal(menuOpen(), true)

    // Ancestor `.pg-list` scrolls -> anchor moves, so menu closes.
    doc.dispatch('scroll', { target: chatList }, true)
    assert.equal(menuOpen(), false)
})

test('point context menu ignores programmatic scroll events but closes on outside wheel', () => {
    const { feed, thinkingBox } = buildShellFixture()
    closeMenu()

    const node = menu(null, [{ label: 'Copy' }, { label: 'Quote' }], { point: { x: 240, y: 180 } })
    assert.ok(node)
    assert.equal(menuOpen(), true)

    // Programmatic chat auto-scroll must NOT close an open right-click context menu.
    doc.dispatch('scroll', { target: feed }, true)
    doc.dispatch('scroll', { target: thinkingBox }, true)
    assert.equal(menuOpen(), true)

    // Wheel inside the menu itself keeps it open.
    const ms = node.querySelector('.ms')
    doc.dispatch('wheel', { target: ms }, true)
    assert.equal(menuOpen(), true)

    // Wheel outside the menu closes it and unregisters the wheel listener.
    doc.dispatch('wheel', { target: feed }, true)
    assert.equal(menuOpen(), false)
    assert.equal((docListeners.get('wheel:1') || new Set()).size, 0)
})

test('tooltips ignore unrelated scroll containers and hide when anchor ancestor scrolls', () => {
    const { chatList, chatMoreBtn, feed } = buildShellFixture()
    chatMoreBtn.dataset.tip = 'Chat actions'
    chatMoreBtn._focusVisible = true

    // Wire tips on a fresh root element for this test.
    const root = new FakeElement('div')
    tips(root)
    root.dispatch('focusin', { target: chatMoreBtn })
    assert.equal(doc.body.children.filter((c) => c.className === 'tip').length, 1)

    // Unrelated chat feed auto-scroll must not dismiss the tooltip.
    win.dispatch('scroll', { target: feed }, true)
    assert.equal(doc.body.children.filter((c) => c.className === 'tip').length, 1)

    // Ancestor container scrolling hides the tooltip.
    win.dispatch('scroll', { target: chatList }, true)
    assert.equal(doc.body.children.filter((c) => c.className === 'tip').length, 0)
})

test('hasOverlayOccluding ignores non-overlapping floating menus but blocks on overlapping menus and modals', () => {
    const stageRect = { left: 760, right: 1260, top: 80, bottom: 780, width: 500, height: 700 }
    const origQsa = doc.querySelectorAll
    try {
        // 1. Left-sidebar GHOST BOT menu (.menu) far from the right browser stage must NOT occlude.
        const leftMenu = new FakeElement('div')
        leftMenu.className = 'menu'
        leftMenu.getBoundingClientRect = () => ({ left: 10, right: 240, top: 520, bottom: 760, width: 230, height: 240 })
        doc.querySelectorAll = (sel) => (sel === FLOATING_OVERLAY_SELECTOR ? [leftMenu] : [])
        assert.equal(hasOverlayOccluding(stageRect), false)

        // 2. Floating popover overlapping the right browser stage MUST occlude.
        const overlapPop = new FakeElement('div')
        overlapPop.className = 'ctx-pop'
        overlapPop.getBoundingClientRect = () => ({ left: 620, right: 860, top: 400, bottom: 720, width: 240, height: 320 })
        doc.querySelectorAll = (sel) => (sel === FLOATING_OVERLAY_SELECTOR ? [overlapPop] : [])
        assert.equal(hasOverlayOccluding(stageRect), true)

        // 3. Hidden overlapping popover must NOT occlude.
        overlapPop.hidden = true
        assert.equal(hasOverlayOccluding(stageRect), false)

        // 4. Command palette (.pal-layer) and modal dialogs ALWAYS occlude regardless of geometry.
        const palette = new FakeElement('div')
        palette.className = 'pal-layer'
        doc.querySelectorAll = (sel) => (sel === MODAL_OVERLAY_SELECTOR ? [palette] : [])
        assert.equal(hasOverlayOccluding(stageRect), true)
        assert.equal(hasOpenOverlay(), false) // selector default is INTERACTIVE_OVERLAY_SELECTOR
        doc.querySelectorAll = () => [palette]
        assert.equal(hasOpenOverlay(), true)

        // 5. Edge-touching rectangles do not intersect.
        assert.equal(rectsIntersect(
            { left: 0, right: 760, top: 80, bottom: 200, width: 760, height: 120 },
            stageRect,
        ), false)
    } finally {
        doc.querySelectorAll = origQsa
    }
})

test('tooltips flip above anchor when placing below would be occluded by native browser stage', () => {
    const origQs = doc.querySelector
    const root = new FakeElement('div')
    const btn = new FakeElement('button')
    btn.dataset.tip = 'Reload'
    btn._focusVisible = true
    btn.getBoundingClientRect = () => ({ left: 820, right: 852, top: 44, bottom: 72, width: 32, height: 28 })
    root.append(btn)
    doc.body.append(root)

    const nativeStage = new FakeElement('div')
    nativeStage.className = 'br-stage is-native'
    nativeStage.getBoundingClientRect = () => ({ left: 760, right: 1260, top: 76, bottom: 780, width: 500, height: 704 })
    doc.querySelector = (sel) => (sel === '.br-stage.is-native' ? nativeStage : null)

    try {
        tips(root)
        // FakeElement defaults offsetHeight = 120; override via createElement for a compact 24px tooltip.
        const origCreate = doc.createElement
        doc.createElement = (tag) => {
            const node = origCreate(tag)
            node.offsetWidth = 80
            node.offsetHeight = 24
            return node
        }
        try {
            root.dispatch('focusin', { target: btn })
            const tip = doc.body.children.find((c) => c.className === 'tip')
            assert.ok(tip, 'tooltip should render')
            const topPx = parseFloat(tip.style.top)
            assert.ok(topPx < 44, `expected tooltip to flip above anchor (top=44), got ${topPx}`)
        } finally {
            doc.createElement = origCreate
            root.dispatch('focusout', { target: btn })
        }
    } finally {
        doc.querySelector = origQs
        root.remove()
    }
})

test('openPalette mounts .pal-layer inside .app-body below Row-1 .pg-titlebar', () => {
    const origQs = doc.querySelector
    const appEl = new FakeElement('div')
    appEl.className = 'app'
    const titlebarEl = new FakeElement('header')
    titlebarEl.className = 'pg-titlebar'
    const appBodyEl = new FakeElement('div')
    appBodyEl.className = 'app-body'
    appEl.append(titlebarEl, appBodyEl)
    doc.body.append(appEl)

    doc.querySelector = (sel) => {
        if (sel === '.app-body') return appBodyEl
        if (sel === '.app') return appEl
        return null
    }
    try {
        openPalette([{ title: 'New chat', group: 'Everywhere', run() {} }])
        assert.equal(paletteOpen(), true)
        const palInBody = appBodyEl.children.find((c) => c.className === 'pal-layer')
        assert.ok(palInBody, '.pal-layer must mount inside .app-body')
        assert.deepEqual(appEl.children, [titlebarEl, appBodyEl], '.app direct children must stay [titlebar, appBody]')
        assert.equal(closePalette(), true)
        assert.equal(paletteOpen(), false)
        assert.equal(appBodyEl.children.length, 0)

        // Fallback to .app when .app-body is absent.
        doc.querySelector = (sel) => (sel === '.app' ? appEl : null)
        openPalette([{ title: 'Settings', group: 'Everywhere', run() {} }])
        assert.ok(appEl.children.some((c) => c.className === 'pal-layer'))
        assert.equal(closePalette(), true)
    } finally {
        closePalette()
        doc.querySelector = origQs
        appEl.remove()
    }
})

test('FLOATING_OVERLAY_SELECTOR registers background, autocomplete, mention, and panel search popovers', () => {
    for (const token of ['.pg-bg-pop', '.pg-ac', '.cm-mention-pop', '.sp-search-pop']) {
        assert.ok(FLOATING_OVERLAY_SELECTOR.includes(token), `FLOATING_OVERLAY_SELECTOR missing ${token}`)
    }
    const stageRect = { left: 760, right: 1260, top: 80, bottom: 780, width: 500, height: 700 }
    const origQsa = doc.querySelectorAll
    try {
        // Hidden autocomplete / mention / search popovers must not report open or occlude.
        const hiddenPops = ['.pg-ac', '.cm-mention-pop', '.sp-search-pop'].map((cls) => {
            const node = new FakeElement('div')
            node.className = cls.slice(1)
            node.hidden = true
            node.getBoundingClientRect = () => ({ left: 800, right: 1000, top: 120, bottom: 320, width: 200, height: 200 })
            return node
        })
        doc.querySelectorAll = (sel) => (sel.includes('.pg-bg-pop') ? hiddenPops : [])
        assert.equal(hasOpenOverlay(), false)
        assert.equal(hasOverlayOccluding(stageRect), false)

        // Visible .pg-bg-pop on the left sidebar blocks approval focus-steal but does not occlude right stage.
        const bgPop = new FakeElement('div')
        bgPop.className = 'pg-bg-pop'
        bgPop.getBoundingClientRect = () => ({ left: 10, right: 234, top: 620, bottom: 740, width: 224, height: 120 })
        doc.querySelectorAll = (sel) => (sel.includes('.pg-bg-pop') ? [bgPop] : [])
        assert.equal(hasOpenOverlay(), true)
        assert.equal(hasOverlayOccluding(stageRect), false)

        // Intersecting .pg-bg-pop or visible .sp-search-pop DOES occlude the right native stage.
        bgPop.getBoundingClientRect = () => ({ left: 620, right: 860, top: 620, bottom: 740, width: 240, height: 120 })
        assert.equal(hasOverlayOccluding(stageRect), true)

        const searchPop = hiddenPops[2]
        searchPop.hidden = false
        doc.querySelectorAll = (sel) => (sel.includes('.sp-search-pop') ? [searchPop] : [])
        assert.equal(hasOpenOverlay(), true)
        assert.equal(hasOverlayOccluding(stageRect), true)
    } finally {
        doc.querySelectorAll = origQsa
    }
})

test('selectTriggerHtml and wireSelect expose synchronous .value, hidden input sync, and onchange firing', () => {
    const html = selectTriggerHtml({
        cls: 'field',
        value: 'wake',
        label: 'Wake agent',
        inputName: 'do_kind',
        attrs: 'data-do-kind',
    })
    assert.match(html, /class="select-btn field"/)
    assert.match(html, /data-input-name="do_kind"/)
    assert.match(html, /<input type="hidden" name="do_kind" value="wake">/)

    const labelWrap = new FakeElement('label')
    const btn = new FakeElement('button')
    btn.className = 'select-btn field'
    btn.dataset.value = 'wake'
    btn.dataset.inputName = 'do_kind'
    const lbl = new FakeElement('span')
    lbl.className = 'sb-label'
    btn.append(lbl)
    const hidden = new FakeElement('input')
    hidden.setAttribute('type', 'hidden')
    hidden.setAttribute('name', 'do_kind')
    hidden.value = 'wake'
    labelWrap.append(btn, hidden)

    const onChanges = []
    const domChanges = []
    const ctrl = wireSelect(btn, {
        options: [
            { value: 'wake', label: 'Wake agent' },
            { value: 'inject', label: 'Inject context' },
            { value: 'none', label: 'Composite only' },
        ],
        value: 'wake',
        onChange: (val, prev) => onChanges.push([val, prev]),
    })
    btn.onchange = (ev) => domChanges.push(ev.target.value)

    assert.equal(btn.value, 'wake')
    assert.equal(lbl.textContent, 'Wake agent')
    assert.equal(hidden.value, 'wake')
    assert.equal(btn._select, ctrl)

    // Programmatic .value assignment updates dataset, label, and hidden input silently.
    btn.value = 'none'
    assert.equal(btn.value, 'none')
    assert.equal(btn.dataset.value, 'none')
    assert.equal(lbl.textContent, 'Composite only')
    assert.equal(hidden.value, 'none')
    assert.equal(onChanges.length, 0)
    assert.equal(domChanges.length, 0)

    // Non-silent setValue fires both onChange and btn.onchange and syncs hidden input.
    ctrl.setValue('inject')
    assert.equal(btn.value, 'inject')
    assert.equal(lbl.textContent, 'Inject context')
    assert.equal(hidden.value, 'inject')
    assert.deepEqual(onChanges, [['inject', 'none']])
    assert.deepEqual(domChanges, ['inject'])
})

function buildDialogFixture({ dismissAttr = 'data-cancel', includeDismiss = true } = {}) {
    const layer = new FakeElement('div')
    layer.className = 'pg-layer open'
    const dlg = new FakeElement('div')
    dlg.className = 'dlg'
    const input = new FakeElement('input')
    input.className = 'field'
    const primary = new FakeElement('button')
    primary.className = 'btn'
    primary.setAttribute('data-default', '')
    let dismissBtn = null
    if (includeDismiss) {
        dismissBtn = new FakeElement('button')
        dismissBtn.className = dismissAttr === 'data-dismiss' ? 'btn' : 'btn quiet'
        dismissBtn.setAttribute(dismissAttr, '')
        dlg.append(input, dismissBtn, primary)
    } else {
        dlg.append(input, primary)
    }
    layer.append(dlg)
    doc.body.append(layer)
    return { layer, dlg, input, dismissBtn, primary }
}

function dispatchBackdropClick(layer, target = layer) {
    let prevented = false
    const downEv = { target, preventDefault() { prevented = true } }
    win.dispatch('mousedown', downEv, true)
    doc.dispatch('mousedown', downEv, true)
    layer.dispatch('mousedown', downEv, false)
    layer.dispatch('click', { target: layer, preventDefault() {} }, false)
    return { prevented }
}

test('wireDialogs preserves dialog focus and pulses dismiss button on backdrop click instead of closing', async () => {
    const origQs = doc.querySelector
    const { layer, dlg, input, dismissBtn } = buildDialogFixture({ dismissAttr: 'data-cancel' })
    doc.querySelector = (sel) => (sel === '.pg-layer' ? layer : null)
    try {
        wireDialogs()
        input.focus()
        assert.equal(doc.activeElement, input)
        assert.equal(dialogOpen(), true)

        // Clicking backdrop preserves focus (preventDefault on mousedown), keeps dialog open, and pulses dismiss button.
        const res = dispatchBackdropClick(layer, layer)
        assert.equal(res.prevented, true, 'backdrop mousedown must preventDefault to avoid blurring dialog input')
        assert.equal(dialogOpen(), true, 'backdrop click must not close modal dialog')
        assert.equal(doc.activeElement, input, 'focused input inside dialog must keep focus')
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), true, 'dismiss button must receive .is-dismiss-hint highlight')

        // Wait for pulse cleanup timer to elapse cleanly.
        pulseDialogDismiss(dlg, { durationMs: 25 })
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), true)
        await new Promise((r) => setTimeout(r, 45))
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), false, '.is-dismiss-hint must clear after duration')
    } finally {
        if (dismissBtn._dismissHintTimer) clearTimeout(dismissBtn._dismissHintTimer)
        closeDialog()
        doc.querySelector = origQs
        layer.remove()
    }
})

test('wireDialogs ignores drag-overshoot from inside dialog and dismisses floating menu first without pulsing', () => {
    const origQs = doc.querySelector
    const { layer, dlg, input, dismissBtn } = buildDialogFixture({ dismissAttr: 'data-later' })
    const anchorBtn = new FakeElement('button')
    anchorBtn.className = 'select-btn'
    dlg.append(anchorBtn)
    doc.querySelector = (sel) => (sel === '.pg-layer' ? layer : null)
    try {
        wireDialogs()
        input.focus()

        // Drag selection starting inside .dlg and releasing over .pg-layer must neither close nor pulse.
        const drag = dispatchBackdropClick(layer, input)
        assert.equal(drag.prevented, false, 'mousedown inside .dlg must not preventDefault')
        assert.equal(dialogOpen(), true)
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), false)

        // Open a floating menu inside the dialog; first backdrop click should close only the menu and keep focus in dialog.
        closeMenu()
        menu(anchorBtn, [{ label: 'Option A' }, { label: 'Option B' }])
        assert.equal(menuOpen(), true)
        const firstClick = dispatchBackdropClick(layer, layer)
        assert.equal(firstClick.prevented, true)
        assert.equal(menuOpen(), false, 'first backdrop click must dismiss open floating menu')
        assert.equal(dialogOpen(), true, 'dialog must stay open after dismissing floating menu')
        assert.equal(dlg.contains(doc.activeElement), true, 'focus must stay inside the dialog after menu closes')
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), false, 'menu-dismiss click must not pulse dialog dismiss button')

        // Second backdrop click (no menu open) pulses the dialog dismiss button.
        dispatchBackdropClick(layer, layer)
        assert.equal(dismissBtn.classList.contains('is-dismiss-hint'), true)
    } finally {
        if (dismissBtn._dismissHintTimer) clearTimeout(dismissBtn._dismissHintTimer)
        closeMenu()
        closeDialog()
        doc.querySelector = origQs
        layer.remove()
    }
})

test('findDialogDismiss supports data-no, data-dismiss, and safely returns null on progress-only dialogs', () => {
    const origQs = doc.querySelector
    const fNo = buildDialogFixture({ dismissAttr: 'data-no' })
    const fDismiss = buildDialogFixture({ dismissAttr: 'data-dismiss' })
    const fProgress = buildDialogFixture({ includeDismiss: false })
    doc.querySelector = (sel) => (sel === '.pg-layer' ? fProgress.layer : null)
    try {
        assert.equal(findDialogDismiss(fNo.dlg), fNo.dismissBtn)
        assert.equal(findDialogDismiss(fDismiss.dlg), fDismiss.dismissBtn)
        assert.equal(findDialogDismiss(fProgress.dlg), null)

        wireDialogs()
        fProgress.input.focus()
        assert.doesNotThrow(() => dispatchBackdropClick(fProgress.layer, fProgress.layer))
        assert.equal(dialogOpen(), true)
        assert.equal(doc.activeElement, fProgress.input)
    } finally {
        closeDialog()
        doc.querySelector = origQs
        fNo.layer.remove()
        fDismiss.layer.remove()
        fProgress.layer.remove()
    }
})
