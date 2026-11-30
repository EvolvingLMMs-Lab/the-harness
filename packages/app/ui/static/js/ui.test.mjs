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
        this.attrs = new Map()
        this.dataset = {}
        this.style = {}
        this.listeners = new Map()
        this.offsetWidth = 160
        this.offsetHeight = 120
        this.hidden = false
        this.disabled = false
        this._innerHTML = ''
    }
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
        if (sel === ':focus-visible') return !!this._focusVisible
        if (sel === '[data-tip]') return !!this.dataset.tip
        return false
    }
    closest(sel) {
        let cur = this
        while (cur) {
            if (cur.matches && cur.matches(sel)) return cur
            cur = cur.parentNode
        }
        return null
    }
    querySelector(sel) {
        if (sel === '.ms') return this.children.find((c) => c.className === 'ms') || null
        return null
    }
    querySelectorAll() { return [] }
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

const { menu, closeMenu, menuOpen, scrollAffectsTarget, tips } = await import('./ui.js')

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
